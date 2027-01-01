# The hook runner contract

Every hook lives in its own folder, and every `*.py` file directly in a folder of [.agents/hooks/](../.agents/hooks/) is a hook, such as `.agents/hooks/preflight-gate/preflight_gate.py`. The folder is also the source of that hook's own Claude Code plugin in the marketplace. The OpenCode and Kilo Code plugin
[.agents/plugin/hooks.js](../.agents/plugin/hooks.js) discovers them at runtime and runs them all. There is no
registry, no manifest, and no list to keep in sync: dropping a folder with its script in that directory is the whole registration step,
and a project that checks out only some of these folders runs only the ones it has.

This file stays in the agent-standards repo only. It is not shipped to consumer projects.

Claude Code, Codex, and GitHub Copilot do not use the runner. They call individual hooks straight from their own
configuration with `--format claude`, `--format codex`, or `--format copilot`. Those wirings are unaffected by anything
below, and a hook that wants to serve them keeps whatever extra formats and modes it needs. They anchor the hook at the
project root themselves and discard a non-zero exit, because those three formats deny with exit 0 on stdout, so a
missing hook allows there for the same reason it allows here.

---

### Discovery

The runner first picks one hooks directory, in this order, and stops at the first match:

1. `<project root>/.opencode/hooks/` whenever that directory exists, even empty, and else `<project root>/.agents/hooks/`
   on the same terms. The `.opencode` folder serves a project that keeps every OpenCode 2.x file there, as
   [agent-compatibility.md](agent-compatibility.md) describes under "Wiring details per surface".
2. Nothing at all when `no-global-hooks` exists in `<project root>/.opencode/` or `<project root>/.agents/`. That file is
   the per-project opt-out from the global fallback, and only its presence counts. It never switches off a project's own
   hooks directory.
3. `.config/agents/hooks/` under the user's home directory, where [GLOBAL_SETUP.md](GLOBAL_SETUP.md) installs the hooks
   (`os.homedir()`, so `%USERPROFILE%` on Windows and `$HOME` elsewhere). The `.agents/hooks/` of the layout before it is
   no longer read.

A hook from the global directory runs exactly like a project one: its working directory and the envelope's `cwd` are
the project root, so the gate protects the open project rather than the home directory. A directory that does not exist
yields no hooks, which allows the call.

Inside the chosen directory, a file is picked up when all of these hold:

1. It sits directly in a folder of `.agents/hooks/`, such as `.agents/hooks/task-list-sync/`, or, from an older layout, directly in `.agents/hooks/` itself. A script two folders down is never run, and neither is anything under `claude/` or `copilot/`, which the runner skips by name.
2. Its name ends in `.py`.
3. Its name does not start with `_` or `.`, so `__pycache__`, editor droppings and a helper module such as `markdown-lint-check/_check_markdown.py` are skipped.
4. Its name is not `gate_rules.py`, the rules file the gate's starter imports, which the runner skips by name. No hook may carry that name.

The choice of directory and its listing are both re-read on every tool call. A hook added mid-session, an opt-out
file created, or a project import landing takes effect on the next call, with no restart and no edit to the plugin.

The first rule is also the one way to keep a script out of the runner. A helper that only one agent calls, from its own wiring and on an event the runner never sees, goes in its own folder inside a folder named for that agent, two folders down, so it costs OpenCode and Kilo Code no interpreter start on every tool call. Two such helpers exist beside the three Claude Code reminders: [.agents/hooks/copilot/prompt-reminder/prompt_reminder.py](../.agents/hooks/copilot/prompt-reminder/prompt_reminder.py), which GitHub Copilot runs on `userPromptTransformed`, and [.agents/hooks/claude/standards-advisory-check/standards_advisory_check.py](../.agents/hooks/claude/standards-advisory-check/standards_advisory_check.py), which Claude Code runs on `PostToolUse`. [.agents/hooks/claude/sync-skill-links/sync_skill_links.py](../.agents/hooks/claude/sync-skill-links/sync_skill_links.py) sits in the same place and is no hook any more: Claude Code ran it on `SessionStart` until its skills became plugins, and now only the global updaters and the global guide run it, to keep the per-skill links in the Codex skills folder. They still ship with every import, because every pathspec pulls `.agents/hooks` whole.

The executable bit is irrelevant. Hooks are always run through the interpreter, so the shebang is decoration and
nothing needs `chmod +x`. This is also why the same file works unchanged on Windows.

---

A copy of the plugin loaded from outside the project (a global install) returns no hooks when the project root ships its own copy that the running agent loads, so that project copy runs the hooks. OpenCode 2.x loads both project copies, `.opencode/plugins/agent-standards/hooks.js` and `.agents/plugin/hooks.js`, so its global copy stands down for either. OpenCode 1.x and Kilo Code load only `.agents/plugin/hooks.js`, so their global copy stands down only for that copy and never for an `.opencode` copy, which they never load, and a project that holds only the `.opencode` copy keeps the gate there through the global copy. In projects without their own copy, the global copy serves them. A project copy never stands down, and a project that ships both copies runs the gate once on OpenCode 2.x, from the `.opencode` copy, because 2.x runs only the first plugin with a given id and loads `.opencode/plugins/` first, measured on 2.0.28, 2.4.2 and 2.5.1. The same rule leaves a project in the `.agents` layout with no gate on those 2.x releases while a global copy is installed: 2.x loads the global copy before the `.agents/plugin` copy, the global copy stands down, and the project copy never runs. "Wiring details per surface" in [agent-compatibility.md](agent-compatibility.md) records both. The two paths are compared after links are followed,
so a `~/.agents` linked to `~/.config/agents` makes the home directory carry the
global copy itself rather than a project copy, and a session started there keeps
the gate.

The plugin has one default export, `{ id, server, setup }`. In the `.agents` layout it is declared by its directory, `./.agents/plugin` in the `plugin` array of `opencode.json`, which every loader resolves to [.agents/plugin/index.js](../.agents/plugin/index.js). In the `.opencode` layout nothing declares it: OpenCode 2.x loads `.opencode/plugins/agent-standards/index.js` by itself, because it loads every plugin folder in `.opencode/plugins/`. OpenCode 1.x and Kilo Code call `server` and get the hooks object this page describes. OpenCode 2.x calls `setup`, where the runner registers the tool `execute.before` hook with the same envelope, plus a session `context` hook that adds the project's reply rules, `.opencode/instructions/reply-rules.md` and else `.agents/instructions/reply-rules.md`, or else the global install's copy, as a system part when no system part carries it yet, followed in a root session by the main-thread reminder described under "Events the other three agents wire directly". The hook adds each of its texts to the system parts once, on every provider. When a request carries the Claude Agent provider's `claudeCodeInstructions` option, the hook changes that option the same way, checked on its own: it takes out the copies it takes out of the system parts, and adds the subagent text, the picked rules and the main-thread reminder there once each, when the option does not hold them yet. On 2.x reply rules and reply checks serve the main thread only: a session the runner places as a child through `session.get({ sessionID })` and its `parentID` gets no reply rules on its model requests, because the hook also takes out the copy 2.0.30 and later load from the `instructions` key of `opencode.json` into every session, from the system parts and from the `claudeCodeInstructions` option the Claude Agent provider builds from them, matched as [agent-compatibility.md](agent-compatibility.md) describes under OpenCode, and its tool calls carry an empty `assistant_text`, so no reply check can block a subagent, while the gate still runs on every call. A session the runner cannot place keeps both, as before. 1.x and Kilo Code do the same with the reply checks, placing the session through `client.session.get`: a child session's tool calls carry an empty `assistant_text` and its finished text parts skip `experimental.text.complete` hooks, while the gate runs for every session and an unplaced session keeps both. Their reply rules still arrive through the `instructions` key of `opencode.json`, which the plugin does not touch. Measured with real turns against a mock model on OpenCode 1.19.0 and Kilo Code 7.8.9, where the task tool's child session answered `session.get` with the caller's id as `parentID` and the root session with none. 2.x has no `experimental.text.complete` and no other hook after a finished reply, because "Only tool execute.before may fail" (`packages/core/src/plugin/hooks.ts`, OpenCode 2.0.26), so a hook that checks prose sees it only at the next tool call there.

### Invocation

The runner spawns each hook as:

```text
<absolute path of python3 or python> -S -E <hook path> --format plain
```

The interpreter is the first `python3` on `PATH` that answers, and the first `python` when no `python3` does, because
Debian and Ubuntu ship no `python` and the python.org Windows installer ships no `python3`. The runner decides on its
first call. It looks each name up
in the absolute `PATH` folders outside the project root only, on Windows with every `PATHEXT` extension in order, runs
`-S -E -c` with a one-line probe under each path it finds in turn, and keeps the first that answers with its own path
and a version of 3.9 or newer, so a Windows Store alias that exists under either name but runs nothing, and an older
Python, are skipped. A path is tried when anything that is not a folder sits there, read without following it,
because a Store alias is a reparse point `stat` cannot follow. On Windows a `.bat` or `.cmd` shim, such as the ones
pyenv-win puts on the path, is probed through `cmd.exe /d /s /c` with the probe code in double quotes, because Node
starts a batch file only through `cmd.exe` and the code holds a space. The runner reads the last two lines of the
answer that hold anything, so a shim may print lines of its own first, and then runs every hook with the interpreter
path the shim's Python reports, never the shim, unless that path is inside the project root, which skips the shim. It never hands the spawn a
bare name, which Windows searches for in the project root first, and it skips an empty, `.` or other relative `PATH`
entry, which resolves against the project root. The sources are under "Wiring details per surface" in
[agent-compatibility.md](agent-compatibility.md). A failed probe is retried on the next call, and when no path
answers no hook runs and the call is allowed. `-S` skips site initialisation and `-E` ignores the
`PYTHON*` environment variables, which takes a slice off the interpreter start the runner pays on every tool call. Both
are safe here only because every hook is standard library only. A hook that needs an installed package does not belong
in this directory.

The working directory is set to the project root, and one JSON object, the envelope, arrives on standard input. There
are no other arguments. Everything a hook needs is in the envelope.

On OpenCode 1.x and Kilo Code the project root is the `worktree` the runtime hands `server` while that path is a git root (a `.git` directory or file) holding the session's start folder, `directory`, compared after links are followed, and lies below the home folder. A home folder that is itself a git repository, as a dotfiles setup makes it, is never the root, so a session started in a folder under it that is no project falls through to the marker search below rather than making home the project. Outside a git repository both runtimes hand `/` as the worktree: OpenCode 1.18.25 sets `worktree` to `"/"` for a project with id `global` and no version control (`packages/opencode/src/project/project.ts`), so a root taken from it made the whole disk the project. There the root is the nearest folder at or above the start folder that holds one of the six `PROJECT_MARKERS` in [.agents/plugin/hooks.js](../.agents/plugin/hooks.js): `.agents/plugin`, `.agents/hooks`, `.opencode/plugins/agent-standards`, `.opencode/hooks`, `.opencode/opencode.json`, where a project that keeps every OpenCode file in `.opencode` holds its configuration, or `opencode.json`. The search stops below the home folder, so the home folder, a folder above it and the filesystem root are never taken as a marked root, and the start folder is the root only when no folder on the way holds a marker. A session started in a subfolder of a project that is not under git still finds the project's hooks that way. OpenCode 2.x follows the same rule, with `location.project.directory`, or `location.directory` when that is empty, as the start folder: that folder is the root when it is a git root itself, and otherwise the same marker search runs from it.

The spawn is asynchronous, with the runner's own 10 second timer. `spawnSync` was measured returning `ETIMEDOUT`
within 100 ms on most tool calls after the first, under the Bun runtime OpenCode 1.18.32 and Kilo Code 7.7.9 ship on
Windows, which skipped every hook on those calls without a trace.

Read standard input as bytes and decode it as UTF-8 yourself. On Windows, `sys.stdin.read()` decodes with the system
code page, which mangles the prose fields.

```python
payload = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace") or "{}")
```

---

### The envelope

```json
{
  "contract": 3,
  "event": "tool.execute.before",
  "session_id": "ses_3f9a1b2c4d",
  "tool_name": "Edit",
  "tool_input": {"file_path": "src/app.py"},
  "agent_type": "general",
  "is_subagent": true,
  "assistant_text": "the newest assistant prose, or an empty string",
  "cwd": "/absolute/path/to/project"
}
```

| Field | Meaning |
| --- | --- |
| `contract` | Envelope version, currently `3`. A hook that does not recognise the value must exit 0. The shipped hooks read a missing field as the current version. |
| `event` | The runtime event that produced the call, `tool.execute.before` or `experimental.text.complete`. |
| `session_id` | The runtime's id of the session the tool call or todo update belongs to, `""` when the runtime gave none. Absent on `experimental.text.complete`. Adding it kept the version at `3`, because a hook that does not read a field is unaffected by it. |
| `tool_name` | The tool about to run, or `""` when the event carries no tool. |
| `tool_input` | The tool's arguments as an object, `{}` when the runtime gave none. |
| `agent_type` | Name of the acting agent, primary or subagent, `""` when no message in the session names one. |
| `is_subagent` | `true` in a child session, `false` in a root session, absent when the session could not be read. |
| `assistant_text` | The newest assistant prose not yet delivered in this session, `""` when there is none. |
| `cwd` | Absolute project root. The same directory the process already runs in, and the root the gate protects. |
| `text` | Only on `experimental.text.complete`: the finished text part. Absent on a tool call. |

Neither runtime names the caller on `tool.execute.before`, whose input is only `tool`, `sessionID` and `callID`. The
runner reads the session with `client.session.get`: a session with a `parentID` is a subagent's child session, and one
without is the main thread. The answer is cached per session for the life of the plugin, and a failed lookup is
retried on the next call rather than cached. The agent name comes from `client.session.messages`, the newest message
carrying an `agent` or `mode` field, because neither runtime's session object has an agent field. Leaving
`is_subagent` out is how a failed lookup fails open: the gate treats anything but a real boolean as an unknown caller
and allows. The runner asks for only the newest eight messages (`query.limit`, which both runtimes answer with the
newest messages in oldest-first order), and reads the whole history only when all eight came back and they still name
no agent or carry no assistant prose.

Version 3 changed two meanings. `agent_type` now names the primary agent as well, so it no longer tells the main thread
from a subagent on its own, and `is_subagent` may be absent. Version 2 always sent `is_subagent`, and a hook reading a
version 2 envelope could treat its absence as `false`.

`assistant_text` is delivered at most once per distinct text per session. The runner does the de-duplication, so a hook
that checks prose does not have to, and a run of tool calls after one reply does not block twice on prose the model
cannot change mid-turn.

The second event is `experimental.text.complete`, which both runtimes fire once per finished text part with input
`{sessionID, messageID, partID}` and output `{text}` (plugin
[types](https://github.com/anomalyco/opencode/blob/dev/packages/plugin/src/index.ts)). The runner hands every hook the
same envelope, but only to a hook that declares the text event (see Applicability below), with `event` set to that
name, `text` holding the part, `tool_name` and `assistant_text` empty, `agent_type` empty and `is_subagent` absent.
Before it runs any such hook the runner places the part's `sessionID` with the same cached `client.session.get` lookup
a tool call uses, and a part from a session placed as a subagent reaches no hook and is stored as written. A part
whose session cannot be placed is handed over as before. A hook that wants to replace the text prints one
JSON object, `{"text": "..."}`, on stdout and exits 0. The next hook sees the replacement, and whatever the last hook
leaves is what the runtime stores in place of the part. The event cannot be denied, so exit 2 means nothing here, and
any other outcome keeps the text as it was. The raw text has already streamed to the screen by then, so the stored
version replaces it once the part is finished. The hook name carries the `experimental` prefix in OpenCode 1.18.32 and
Kilo Code 7.7.9, so recheck it on every upgrade.

---

### Applicability

Every hook runs on every tool call. There is no declaration of which tools a hook cares about, and the runner never
decides whether a hook is relevant to a call.

That decision belongs to the hook because it is a rule, and rules do not live in the plugin. A declaration would also
be a second place to keep the truth, free to drift from the code it describes, and a hook could not change its mind
about what it cares about without an edit somewhere else.

The one exception is `experimental.text.complete`, which fires once per finished text part, several times in a single
reply, and which only a hook that rewrites prose has any use for. A hook opts in with one module-level line near the
top of the file, read the same way as `HOOK_ORDER`:

```python
HOOK_TEXT_EVENT = True
```

A hook without that line never sees the event, so a text part costs no interpreter start for the gate, the task list
or the markdown lint. `no_ai_markers_check.py` is the one shipped hook that declares it.

The cost on a tool call is one interpreter start for a hook that turns out not to apply. Keep the not-applicable path
at the top of `main()` and return 0 before doing any real work.

```python
if payload.get("event") != "tool.execute.before":
    return 0

if not payload.get("assistant_text", "").strip():
    return 0
```

---

### Order

Hooks run in ascending `HOOK_ORDER`, and ties break on the file name. Declare it as a plain module-level integer near
the top of the file:

```python
HOOK_ORDER = 10
```

The runner reads it, and `HOOK_TEXT_EVENT`, out of the first 16384 characters of the file. A hook that declares
nothing gets `100`, which puts it after the shipped hooks and keeps a third hook working before anyone thinks about
ordering.

The gate is the one hook in two files. [.agents/hooks/preflight-gate/preflight_gate.py](../.agents/hooks/preflight-gate/preflight_gate.py) is the starter, the file the runner and every other wiring start, and it declares the order. The rules sit beside it in [.agents/hooks/preflight-gate/gate_rules.py](../.agents/hooks/preflight-gate/gate_rules.py), which the starter loads by that path with Python's source loader, after taking its own folder off the import path, because Python "always recompiles and does not store the result for the module that's loaded directly from the command line" ([Python tutorial, "Compiled" Python files](https://docs.python.org/3.14/tutorial/modules.html#compiled-python-files)) and the source loader reads and keeps a compiled copy in `__pycache__`, or, on an interpreter with a [pycache prefix](https://docs.python.org/3.14/library/sys.html#sys.pycache_prefix), "a parallel directory tree rooted at this directory, rather than from `__pycache__` directories in the source code tree". Measured on Python 3.14.10 on Linux, a start of the gate went from about 185 milliseconds to about 100 once the compiled copy exists. Every hook Python keeps exactly one compiled copy of the rules, and a second start loads it without writing it again. The starter changes the interpreter's settings only around `spec.loader.get_code`, the one call that reads or writes that copy, and puts them back before the rules run, so every other import, the standard library's included, goes as the interpreter was started. The copy is kept only in a place Rule A protects on the claude format, so the main thread can never plant one that the gate then runs. Beside the rules, in their `__pycache__`, is the first place whenever that folder can be written. That folder is the gate's own folder, which Rule A protects as the plugin root, the user-level install or the project. So the starter sets `sys.pycache_prefix` to `None` for that call, which keeps the copy there even when the interpreter was given a pycache prefix of its own, with `-X pycache_prefix` or a `PYTHONPYCACHEPREFIX` it reads, and when it was started with `-E` or `-I` while `PYTHONPYCACHEPREFIX` is set, the variable a launcher hands its prefix in and which `-E` makes Python ignore (["Ignore all PYTHON* environment variables"](https://docs.python.org/3.14/using/cmdline.html#cmdoption-E)). It also turns writing back on for that call when `-B`, `PYTHONDONTWRITEBYTECODE` or [`sys.dont_write_bytecode`](https://docs.python.org/3.14/library/sys.html#sys.dont_write_bytecode) switched it off, since "you can set it yourself to control bytecode file generation". When the rules' folder cannot be written, the starter uses `CLAUDE_PLUGIN_DATA` as the prefix, when that is an absolute path to a folder that can be written. Claude Code sets that variable for every hook of a plugin, as `~/.claude/plugins/data/<id>/`, which it describes as "created on first reference and kept across plugin updates" and exports to hook commands ([plugins reference, "Environment variables"](https://code.claude.com/docs/en/plugins-reference#environment-variables), read on 2026-12-31). Rule A protects it on the claude format twice over, as a folder under `plugins/` in a Claude Code configuration folder and as the folder `CLAUDE_PLUGIN_DATA` names. Anywhere else nothing is written, a copy beside the rules is read when one exists, and otherwise the rules are compiled from source. A copy is checked against the source's time of change and size like any other, so an update of the rules takes effect on the next start. A copy whose header is valid and whose body cannot be read, and any error while the starter places the copy, make it compile the rules from source, so no copy outside those places is ever read. [../tools/tests/test_gate_starter_cache.py](../tools/tests/test_gate_starter_cache.py) proves each trigger on the hook Python: `test_the_first_start_keeps_exactly_one_compiled_copy_of_the_rules_in_a_protected_place` and `test_the_second_start_loads_the_compiled_copy_without_writing_it_again` run the wiring's own start, a start with `-B`, one with an own prefix below a file, one with an own prefix elsewhere, one with `PYTHONPYCACHEPREFIX` set under `-E`, and one with a read-only rules folder, `test_a_replaced_rules_file_takes_effect_on_the_next_start` proves the copy is replaced when the rules change, and `test_a_copy_planted_under_the_interpreter_s_own_prefix_is_never_read` proves a planted copy outside those places never decides. `test_a_main_thread_write_where_the_starter_keeps_the_compiled_rules_is_denied_on_the_claude_format` in [../tools/tests/test_preflight_gate.py](../tools/tests/test_preflight_gate.py) proves Rule A denies a main-thread write in both places. The `hooks-on-every-os` CI job runs the starter suites with macOS's `/usr/bin/python3` as the hook Python too. That Python 3.9.6 kept no compiled copy of the rules when the wirings start it with `-E`, neither beside them nor where `importlib.util.cache_from_source` points. No Apple page documents the cause. Two community reports describe it: [danfoygel/bugflow pull request 146](https://github.com/danfoygel/bugflow/pull/146), "macOS's Python ignores `PYTHONPYCACHEPREFIX`, which its `/usr/bin` launcher relies on", and [oratta/claude-harness issue 933](https://github.com/oratta/claude-harness/issues/933), which measured 37 milliseconds for `import json` without flags and 81 with `-E`. On Linux with Python 3.14.10, measured on 2026-12-31 as the median of 15 starts of the gate on a `Write` call against the starter of the previous release, an ordinary start beside the rules took about 107 milliseconds before and 105 after, a start with `-B` went from about 181 to about 102, a start with an own prefix that cannot be written from about 284 to about 214, and a start with `PYTHONPYCACHEPREFIX` set under `-E` took about 101 before and 102 after. The rest of the start with an unwritable own prefix is the interpreter compiling the standard library modules the gate imports, which its own prefix setting causes and which the starter leaves alone, because it changes the settings only for the rules. Loading by path means no package, extension module or standard module name planted in that folder can stand in for the rules, and the compiled copy is the one route left, listed under "What the gate cannot place" in [agent-compatibility.md](agent-compatibility.md). The runner skips `gate_rules.py` by name, so it never starts the rules as a second hook on every tool call. A starter that cannot load the rules exits 0, which allows the call, and writes one line to stderr, `preflight-gate: gate_rules failed to load: <type>: <message>`, with every character that cannot be printed replaced by `?` and the message cut to 300 characters. Its stdout depends on the format. On `--format claude` it prints one fixed JSON object, `{"systemMessage": "Preflight gate rules failed to load, so every tool call is allowed. Run the gate by hand to see the error."}`, which Claude Code shows the user as a warning and which holds no decision. On `codex`, `copilot` and `plain` stdout stays empty, so the runner sees an ordinary allow. The vendor quotes are under "Hook enforcement" in [agent-compatibility.md](agent-compatibility.md). The stderr line is seen almost nowhere. The runner drops it on exit 0, because it reads stderr only on exit 2. [.codex/config.toml](../.codex/config.toml) and [.github/hooks/preflight.json](../.github/hooks/preflight.json) send it to the null device. Claude Code shows the stderr of a hook that exits 0 only in its debug log. So the line is visible in the Claude Code debug log and in a terminal where someone starts the gate by hand, and nowhere else. A rules folder that cannot be written moves the compiled copy under `CLAUDE_PLUGIN_DATA`, or keeps none. [.agents/hooks/.gitignore](../.agents/hooks/.gitignore) keeps every `__pycache__` folder under the hooks out of git, in this repository and in a project that imported them.

Current values:

| Order | Hook | Why there |
| --- | --- | --- |
| 10 | `preflight_gate.py` | A policy denial about the action being attempted outranks a note about prose already sent. |
| 20 | `no_ai_markers_check.py` | Formatting, checked only when there is new prose to check. It is also the one hook that rewrites a finished text part. |
| 30 | `question_numbering_check.py` | Numbered questions, checked on new prose. It never takes the text event. Ties at 30 resolve by file name. |
| 30 | `task_list_sync.py` | Bookkeeping, and it never denies. On the plain runner format it syncs live tool todos into the list of the envelope's `session_id`. |
| 40 | `markdown_lint_check.py` | Gated behind `--format claude` only. It exits 0 at once on the plain format. |

The first denial stops the chain. Later hooks are not run.

---

### Question numbering check

`question_numbering_check.py` runs at order 30 on the OpenCode and Kilo Code
runner only. It denies with exit 2 when the newest assistant prose holds a
question line that is not numbered. A question written as a heading counts by
the number after its heading marks, so `#### 7.1. Should the job delete old copies?`
passes, as the Questions section of the reply rules asks, and the status block
lines are never read as questions. It declares `HOOK_TEXT_EVENT = False`, so
it never sees `experimental.text.complete`. Claude Code, Codex, and GitHub
Copilot call hooks with their own formats and do not run this hook unless it
is wired there, which it is not.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Allow. The hook did not apply, or it applied and found nothing. Stdout is ignored, except the replacement text on `experimental.text.complete`. |
| 2 | Deny. The runner aborts the tool call and shows the hook's stderr to the model. |
| anything else | Allow. |

Exit 2 is the only denial, which means nothing else in the hook may exit 2 on your behalf. `argparse` exits 2 on a
usage error, so either parse arguments yourself or catch `SystemExit`. A hook that exits 2 because of a bad flag looks
exactly like a hook that blocked the call.

Write the denial reason to stderr as UTF-8 bytes. It is the entire message the model sees, so it has to say what was
blocked and what to do instead. A hook that exits 2 with empty stderr gets a bare `Blocked by <file name>.`

```python
sys.stderr.buffer.write(reason.encode("utf-8"))
sys.stderr.buffer.flush()
return 2
```

---

### Python floor

Every hook runs on Python 3.9 or newer, the version macOS ships as `/usr/bin/python3`. Nothing in a hook may need a
newer Python: no `X | None` annotation without `from __future__ import annotations`, no `zip(strict=)`, no dataclass
`slots` or `kw_only`, and `tomllib`, new in 3.11, only inside a `try` that falls back. The gate reads the standard
library's module names from `sys.stdlib_module_names`, new in 3.10, and on 3.9 from the library folder itself.
`no_ai_markers_check.py` reads the Codex hook tables with `tomllib` and, on 3.9 and 3.10, line by line with the same
result. [../tools/tests/test_hook_python_floor.py](../tools/tests/test_hook_python_floor.py) parses every hook with
`ast.parse(feature_version=(3, 9))` and refuses each of those uses, and CI runs the hook tests with Python 3.9 as the
hook interpreter, which `AGENT_STANDARDS_HOOK_PYTHON` names.

The floor is 3.9 because that is the `/usr/bin/python3` of macOS, the one Python every Mac has. Every POSIX wiring
picks its interpreter the way the runner does: `python3`, then `python`, at every absolute `PATH` folder in order, and
the first that runs `-S -E -c` with a version check wins, and no later one is started. The Store alias, which prints "Python
was not found" and exits 9009, and an older Python give way to the next match of the same name before the next name
is tried. An empty or relative `PATH` entry is skipped, because the command runs in the project folder, where it would
find a file the project ships. The pick walks `PATH` one folder at a time by parameter expansion, `d="${p%%:*}"` then
`p="${p#*:}"` on `p="$PATH:"`, and never splits an unquoted `$PATH` on `IFS=:`, because zsh splits no unquoted
parameter: `SH_WORD_SPLIT` "Causes field splitting to be performed on unquoted parameter expansions", and it is off by
default (`https://zsh.sourceforge.io/Doc/Release/Options.html`, read on 2027-01-01). Codex runs a POSIX hook command in
the user's shell: at tag `rust-v0.178.0` of `https://github.com/openai/codex`, `build_hooks_config` in
`codex-rs/core/src/session/mod.rs` takes the session shell with `derive_exec_args("", /*use_login_shell*/ false)`, which
`codex-rs/core/src/shell.rs` turns into `<shell> -c` for zsh, bash and sh, and with no session shell `build_command` in
`codex-rs/hooks/src/engine/command_runner.rs` runs `$SHELL -lc` (read on 2027-01-01). "Starting with macOS 10.15,
your Mac uses zsh as the default login shell and interactive shell" (`https://support.apple.com/en-us/102360`, read on
2027-01-01). A walk by word splitting sees the whole `PATH` as one folder in zsh, finds no Python, and the gate then
allows every call, which was measured on zsh 5.9.3: the gate command of 1.3.0 denied a main-thread edit in `sh` and
bash and allowed it in `zsh -c` and `zsh -lc`. Every string the walk touches is quoted, so no `PATH` folder is globbed
in any shell or under any zsh option, and the pick needs no `set -f`. [../tools/tests/test_interpreter_pick.py](../tools/tests/test_interpreter_pick.py)
runs the pick in `sh`, bash, dash, BusyBox `sh` and `zsh -c`, [../tools/tests/test_claude_wiring.py](../tools/tests/test_claude_wiring.py)
runs its stub interpreter cases in `zsh -c` too, and the Claude Code hook shell suite and the Codex and Copilot wiring
suites run the hook commands in `zsh -c` and `zsh -lc`, with startup files that set typical options, and strict ones
for the gate. The pick is `PYTHON_PICK` in [../tools/plugin_model.py](../tools/plugin_model.py),
which the POSIX part of every Claude Code hook command starts with, and the Codex, Copilot and global wirings carry the
same text. Every PowerShell wiring picks its interpreter with `POWERSHELL_PICK` of the same file, built on the same
`PYTHON_FLOOR`: `python3`, `python`, then `py`, each through `Get-Command -All` in `PATH` order, kept only when its
folder is an absolute `PATH` entry, and the first that runs `-S -E -c` with the version check wins. That check also
prints `sys.executable`, base64-encoded UTF-8 so a user folder with letters outside the console code page arrives
intact, and the hook then runs that interpreter, by its absolute path, and only when the path is absolute and names an
existing file (`Test-Path -LiteralPath -PathType Leaf`). The name that passed the check is never started a second time,
so what ran the check and what runs the hook are the same interpreter: `py` resolves to an installed Python each time
it starts, and a `.cmd` or `.bat` file can answer the check and do something else on the next start. The POSIX pick
needs no such step, because it starts the very file, `"$d/$n"`, that it checked. A labelled loop,
`:pick foreach`, leaves every name and every match with `break pick` the moment one passes, so no later Python is
started, not even to check its version. On Windows an absolute entry starts with a drive letter and a separator or is
a UNC path, the rule `.agents/plugin/hooks.js` uses, so `\x` and `C:x`, which the current drive resolves, are skipped.
`py` is the last name the PowerShell pick tries, and the POSIX pick never tries it, because the python.org Windows
installer puts `python` and the `py` launcher on the path and no `python3`, and Windows is where the PowerShell part
runs. The launcher reads no shebang line on `py -S -E <script>`: `parseCommandLine` in `PC/launcher2.c` of CPython 3.13
(`https://raw.githubusercontent.com/python/cpython/3.13/PC/launcher2.c`, read on 2026-12-31) takes only the first
argument as a launcher option and sets the script file only when the rest of the command line does not start with
`-`, so the shebang search the docs describe, "this form will search the executable PATH for a Python executable
matching the name provided as the first argument" (`https://raw.githubusercontent.com/python/cpython/3.13/Doc/using/windows.rst`, read on 2026-12-31),
never starts for a hook. Running `sys.executable` holds even so, because the launcher's choice can still change between
two starts through `PY_PYTHON` or `py.ini`. The absolute-folder filter is needed because PowerShell 7.4.6 lists a `python3` that a relative entry such as `rel` reaches
as `rel/python3`, measured in the `mcr.microsoft.com/powershell:7.4-debian-12` image, and would start it. A launch
that throws, such as a stale Store alias, counts as a miss. Its
`case` pattern opens with `(`, because bash 3.2, the `/bin/sh` of macOS, refuses a `case` pattern without it inside
`$( )` with "syntax error near unexpected token `;;'", measured in the `bash:3.2` image (bash 3.2.57). The updaters
pick the Python for the skill link hook the same way: `sync_skill_links` in `global/bin/update-global.sh` walks the
absolute `PATH` folders, and `Sync-SkillLink` in `global/bin/update-global.ps1` tries every match `Get-Command -All`
lists in an absolute `PATH` folder, because PowerShell 7.4 lists a `python3` a `.` entry finds in the current folder.

The pick costs one extra Python start on every hook call, and no cache saves it, because a file that named the
interpreter would let anything that can write it choose what runs every hook. The median of 200 runs of
`python3 -S -E -c pass`, measured on 2027-01-01 with Python 3.14 and `PATH` holding the system folders only, was
9.1 ms bare and 22.3 ms behind the pick in the Linux host's `sh` (bash 5.3), 10.9 ms and 22.0 ms in zsh 5.9.3,
8.5 ms and 21.7 ms in Alpine's BusyBox `sh`, and 11.2 ms and 22.5 ms in bash 3.2.57. The earlier walk by word
splitting cost 22.9 ms, 24.6 ms and 23.7 ms in the same `sh`, BusyBox `sh` and bash 3.2.57, and in zsh it found no
Python. On 2026-12-30 the pick that tried one path per name cost the same within 0.5 ms as that earlier walk, and a
full gate run on a `Bash` call took a median of 58.4 ms bare and 71.9 ms with it, and the time a model takes to
produce a tool call is far longer. A `python3` that is a pyenv shim costs about 45 ms more per start, measured
the same way, and the pick starts it twice.

---

### Claude Code on Windows

Every Claude Code hook command is in shell form with no `shell` field, which the hooks docs describe as: "The value
`"bash"` runs the command in Git Bash on Windows and in `sh` on macOS and Linux, and `"powershell"` runs it in
PowerShell. Defaults to `"bash"`, or to `"powershell"` on Windows when Git Bash isn't installed"
([hooks docs](https://code.claude.com/docs/en/hooks), the `shell` field, read on 2026-12-31). Git for Windows is
optional since Claude Code 2.1.120: "Windows: Git for Windows (Git Bash) is no longer required", and "when absent,
Claude Code uses PowerShell as the shell tool" ([changelog](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md),
2.1.120). For PowerShell, "Claude Code auto-detects `pwsh.exe`, the PowerShell 7 and later executable, and falls back
to `powershell.exe` for Windows PowerShell 5.1" (same page, "Windows PowerShell tool").

So each handler carries one command that is valid both as POSIX `sh` and as PowerShell. The map in
[../tools/plugins.yaml](../tools/plugins.yaml) names only the script and its arguments in a `run` field, and
`hook_command` in [../tools/plugin_model.py](../tools/plugin_model.py) renders the command, with the gate's as the
example:

```text
set -- `#; try { $ErrorActionPreference = 'Continue'; Microsoft.PowerShell.Management\Set-Location -LiteralPath $env:CLAUDE_PROJECT_DIR -ErrorAction Stop; <POWERSHELL_ABSOLUTE>if ("$env:CLAUDE_PLUGIN_ROOT" -match $abs) { <POWERSHELL_FIRST_PYTHON>"$env:CLAUDE_PLUGIN_ROOT/preflight_gate.py" --format claude } } } catch {}; exit 0 <#` ; cd "${CLAUDE_PROJECT_DIR}" && <PYTHON_PICK>"${CLAUDE_PLUGIN_ROOT}"/preflight_gate.py --format claude ; exit 0 #>
```

In `sh`, the text between the backticks starts with `#`, so it is a comment and the command substitution is empty:
`set --` does nothing, the POSIX part after it runs and ends with `exit 0`, and the closing `#>` is a comment. In
PowerShell the backtick escapes the `#`, which becomes an argument of `set`, the alias of `Set-Variable`. The
PowerShell part runs, sets `$ErrorActionPreference` to `Continue`, moves to the project with `Set-Location
-LiteralPath`, and only when `$env:CLAUDE_PLUGIN_ROOT` is an absolute path picks its interpreter, runs the script from
the plugin folder and ends with `exit 0`. `<#` opens a block comment that hides the POSIX part up to the closing `#>`.
`<POWERSHELL_ABSOLUTE>` and `<POWERSHELL_FIRST_PYTHON>` stand for the two halves of `POWERSHELL_PICK`, the rule that
sets `$abs` to what an absolute path looks like and the pick itself, so the plugin root passes the rule the pick applies
to every `PATH` folder. An empty or relative plugin root would name a script under the project folder, so with one the
part starts no Python at all, not even to check its version. `<PYTHON_PICK>` stands for the POSIX pick, and both picks
end by starting the picked Python with `-S -E`. The whole PowerShell part sits in a `try` with an empty `catch`, so a
project folder it cannot enter, or anything else that throws, still ends in `exit 0`.

The part calls every cmdlet by its module-qualified name, `Microsoft.PowerShell.Core\Get-Command`,
`Microsoft.PowerShell.Management\Set-Location`, `Split-Path` and `Test-Path`, so a function or alias of the same name
that a profile defines does not run in its place, because a qualified name skips both. `set` at the start stays bare,
because the same text runs in `sh`, where `Microsoft.PowerShell.Utility\Set-Variable` reads as a command that does not
exist and writes "command not found" to standard error on every hook call. A profile can still replace `set`: `Set-Alias
set Write-Output` succeeds without `-Force` in pwsh 7.4.6, measured in the `mcr.microsoft.com/powershell:7.4-debian-12`
image, because the alias carries no option that protects it. A profile that can do that can also `exit 0` before the
hook runs, so the defence is the gate's own: on the claude format it denies a main-thread write to the user's profile
files and module folders, as "Known limits of Rule A" in [agent-compatibility.md](agent-compatibility.md) lists.

`$ErrorActionPreference` is set because a profile may set it to `Stop`, and in Windows PowerShell 5.1 a line that a
native command writes to a redirected standard error then becomes a terminating error, so a Python that writes a warning
while answering the version check would be skipped. PowerShell 7.2 changed that: "Beginning in PowerShell 7.2, error
records redirected from native commands, like when using redirection operators (`2>&1`), aren't written to the `$Error`
variable and the preference variable `$ErrorActionPreference` doesn't affect the redirected output"
(`https://raw.githubusercontent.com/MicrosoftDocs/PowerShell-Docs/main/reference/7.4/Microsoft.PowerShell.Core/About/about_Preference_Variables.md`, read on 2026-12-31).
The test for it therefore fails without the setting only under Windows PowerShell 5.1, which the Windows CI leg
runs.

The PowerShell part reads both paths straight from the environment, `$env:CLAUDE_PROJECT_DIR` and
`"$env:CLAUDE_PLUGIN_ROOT/<script>"`, and holds no `${` placeholder, which `hook_command` checks. The docs say a hook
"can read the `CLAUDE_PROJECT_DIR` environment variable" and that "A plugin's hook scripts can also read the
`CLAUDE_PLUGIN_ROOT` and `CLAUDE_PLUGIN_DATA` variables". Claude Code also "rewrites the `${CLAUDE_PROJECT_DIR}`,
`${CLAUDE_PLUGIN_ROOT}`, and `${CLAUDE_PLUGIN_DATA}` placeholders in a PowerShell shell-form command to PowerShell's
`${env:NAME}` form" ([hooks docs, Reference scripts by path in PowerShell
hooks](https://code.claude.com/docs/en/hooks#reference-scripts-by-path-in-powershell-hooks)). That rewrite reaches only
the POSIX part, inside the block comment, so the PowerShell part runs the same whether Claude Code rewrites the
command or not. A path is never parsed as code, because PowerShell reads the value of `$env:` after parsing: a folder
named `it's`, `cost $HOME` or `a[1]` works, and `-LiteralPath` keeps the brackets from being read as a wildcard.

The PowerShell part uses nothing newer than PowerShell 3, no `&&` and no `??`, so Windows PowerShell 5.1 can run it.
It holds no `#` and no backtick, and the POSIX part holds no `#>`, which `hook_command` checks. The `run` field is
refused unless its script is the bare file name of a `.py` file of the hook's folder and every argument is letters,
digits, `_` and `-` after up to two leading hyphens, so no backtick, `<#`, `#>`, `$` or quote reaches either part.

The docs name no flag Claude Code passes to PowerShell when it starts a hook. `-NoProfile` appears there only in a
user's own `args` example: "The `-NoProfile` flag skips loading your PowerShell profile so the hook starts fast"
([hooks docs](https://code.claude.com/docs/en/hooks), read on 2026-12-31), and the hooks guide warns that "Hooks run in
non-interactive shells, but Git Bash and some configurations ... still source your profile"
([hooks guide, Shell profile output before the JSON](https://code.claude.com/docs/en/hooks-guide)). Whether Claude Code
loads the PowerShell profile is unverified, so the PowerShell part is written to work when it does. It sets nothing
strict mode refuses, and a profile that turns on `Set-StrictMode -Version Latest` and `$ErrorActionPreference = "Stop"`
still ends with the gate's JSON as the whole of standard output, which
`test_the_gate_command_denies_with_a_powershell_profile_that_turns_on_strict_mode` proves in `pwsh` on Linux and macOS.
A profile that writes to standard output is the one case the command cannot cover: its line comes before the hook's
JSON, and the docs say other text there "keeps Claude Code from reading the object as JSON", so the hook's answer is
lost and the call goes ahead, as a failed hook does.

Measured on 2026-12-31: the gate's command denies a main-thread source edit in `dash` 0.5.12 and bash 5.2.37 (the
`python:3.14-slim` image), bash 3.2.57 and BusyBox 1.38.0 `sh` (the `bash:3.2` image), and pwsh 7.4.6 (the
`mcr.microsoft.com/powershell:7.4-debian-12` image), with and without the placeholder rewrite, and with project and
plugin folders named `my folder`, `it's`, `cost $HOME` and `a[1]`. Windows PowerShell 5.1 and `pwsh` on Windows are not
measured here. [../tools/tests/test_claude_hook_shells.py](../tools/tests/test_claude_hook_shells.py) runs every
command on a real payload of its event, checks that the picked Python starts the hook's own script, and has every hook
plugin act on one payload in every shell, a deny, a block or context handed back.
[../tools/tests/test_claude_wiring.py](../tools/tests/test_claude_wiring.py) and
[../tools/tests/test_claude_wiring_powershell.py](../tools/tests/test_claude_wiring_powershell.py) run the POSIX and
the PowerShell pick on stub interpreters, and the PowerShell cases check that no Python after the first good one is
started. The `hooks-on-every-os` job runs them on Windows Server 2025 in `pwsh` and in Windows PowerShell 5.1 with no
`sh.exe` on the path, and on Linux and macOS in `pwsh`.

Every handler also sets `onFailure: continue`, which the docs say "Requires Claude Code v2.1.295 or later", and
`_handler` in [../tools/plugin_model.py](../tools/plugin_model.py) refuses a handler without it. Claude Code 2.1.299
changed what a failing hook does without Git Bash: "Windows: Fixed PreToolUse and PermissionRequest hooks that set no
shell failing open when Git for Windows isn't installed; a guard that fails now blocks the call"
([changelog](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)), and the hooks docs give the fix for a
hook whose call should go ahead: "The call should go ahead when the hook fails: add `"onFailure": "continue"` to the
hook" ([hooks docs, Failed hooks on Windows without Git
Bash](https://code.claude.com/docs/en/hooks#failed-hooks-on-windows-without-git-bash)). So a hook that cannot start
at all lets the call go ahead in either shell.

The other forms were weighed and left out. A handler with `"shell": "powershell"` beside a second one with
`"shell": "bash"` would run both on a Windows machine that has Git Bash, so every hook would run twice there. Exec form,
`command` plus `args` with no shell, names one program, but no one name works everywhere: the python.org Windows
installer ships no `python3`, macOS and Debian ship no `python`, and the docs say "On Windows, exec form requires
`command` to resolve to a real executable such as a `.exe`", so the Store alias and a pyenv-win `.bat` shim fail.
Exec form also has no `cd`, which every command needs to start in the project.

---

### Failing open

A broken hook must never break a session. The runner treats all of these as an allow and moves to the next hook:

- the file is missing or cannot be opened, in which case it is dropped before it is ever run
- the file is not valid Python
- the interpreter is absent or fails to spawn
- the hook crashes, is killed by a signal, or exceeds the 10 second timeout, in which case the runner kills it
- the hook exits with any code other than 2

The first of those matters more than it looks. Python exits 2 when it cannot open the script it was handed, and 2 is
the denial code, so the runner reads every candidate file itself and skips the ones it cannot open rather than letting
the interpreter turn an I/O error into a block. Reading it first does not cover every case: the file can go between
the listing and the run, and on the `windows-2025` runner the runner read a hook that an `icacls` deny entry kept
Python from opening. So an exit 2 whose stderr is the one line Python writes for that, `<interpreter>: can't open file
'<the hook>': [Errno <n>] <reason>`, from `pymain_run_file` in
[Modules/main.c](https://github.com/python/cpython/blob/3.14/Modules/main.c), allows as well. The line must name the
hook's own path, as written or, from Python 3.14, with its backslashes doubled, and start with an absolute path, which
no denial reason does.

A session the runner cannot read leaves `is_subagent` out of the envelope, which the gate reads as an unknown caller.

An unreadable hooks directory yields no hooks, which allows every call. Write your own hook the same way:
wrap the body in `try` and return 0 on any exception.

---

### Events the other three agents wire directly

The runner has one event plus the `todo.updated` runner event in `hooks.js`, which hands live tool todos to every
hook with `tool_name` set to `todo` and the update's `sessionID` as `session_id`. The three agents that call hooks from their own configuration have many, and
the table below is what this repo wires today. Each cell names the event in that agent's own spelling.

| Hook | Claude Code | Codex | GitHub Copilot |
| --- | --- | --- | --- |
| `preflight_gate.py` | `PreToolUse` | `PreToolUse` | `preToolUse` |
| `no_ai_markers_check.py` | `MessageDisplay`, `Stop` | `Stop` | `agentStop` |
| `task_list_sync.py` | `TaskCreated`, `TaskCompleted`, `PostToolUse` on `mcp__ccd_turn__update_plan` and `TaskUpdate`, `SessionStart`, `PreCompact`, `Stop` | `PostToolUse` on `update_plan`, `SessionStart` | not wired |
| `markdown_lint_check.py` | `PostToolUse` on `Edit`, `Write`, `MultiEdit` | not wired | not wired |
| `claude/standards-advisory-check/standards_advisory_check.py` | `PostToolUse` on `Edit`, `Write`, `MultiEdit` | not wired | not wired |
| `copilot/prompt-reminder/prompt_reminder.py` | not wired | not wired | `userPromptTransformed` |
| `claude/preflight-reminder/preflight_reminder.py` | `SessionStart` | not wired | not wired |
| `claude/background-subagent-reminder/background_subagent_reminder.py` | `SessionStart` | not wired | not wired |
| `claude/subagent-reminder/subagent_reminder.py` | `SubagentStart` | not wired | not wired |

Three limits behind that table are worth knowing before extending it.

Only Claude Code has task events. `TaskCreated` and `TaskCompleted` carry `task_id` and `task_subject`, and no
task-updated event exists on any of the three, so a status change in between comes from `PostToolUse` on the
`TaskUpdate` tool, whose `tool_input` carries `taskId` and `status`, and `deleted` takes the item off the list.
Every payload carries the session id the hook files the list under, `session_id` on Claude Code and Codex, so each
chat keeps its own list, in `sessions/<session id>/tasks.md` under `CLAUDE_PLUGIN_DATA` or else in the user's cache
folder, and never in the project. The task id is written between backticks in the file, for example
``- [open] `feat:001`: subject``, and a bare id with no backticks is still read back. The hook also takes the plan of
the Claude desktop app's `mcp__ccd_turn__update_plan` tool, a full `items` list or an `advance`, `done` or `start`
delta, and of Codex's `update_plan` tool, always a full `plan` list, from `PostToolUse` into a Plan section of the
same file, and the `Stop` guard blocks on an unfinished Task-tool item only, never on a plan step. Copilot keeps no
list, because its hooks reference gives its `update_todo` tool no argument schema. The docstrings of the modules in
[.agents/hooks/task-list-sync/](../.agents/hooks/task-list-sync/) hold every rule.

No agent delivers `additionalContext` from a pre-compact event. Claude Code lists the delivery points for the field and
`PreCompact` is not among them, Codex gives `PreCompact` the common output fields only, and Copilot marks `preCompact`
as notification only. The `PreCompact` entry above is therefore wiring against a future, and the mechanism that
actually carries a task list through a compaction is `SessionStart` firing again with `source` set to `compact`, which
both Claude Code and Codex document.

OpenCode and Kilo Code have neither a session-start nor a pre-compact event, so nothing can be injected at either
point. Both texts go on every prompt instead. The plugin places each session through `client.session.get` on 1.x and
Kilo Code and `ctx.session.get` on 2.x, then adds one text, on 1.x and Kilo Code as a synthetic text part appended to
each user message through `chat.message`, on 2.x as a system part on each model request through the session `context`
hook:

- A root session gets the main-thread reminder, the same text Codex and Copilot inject on every prompt, which points at the reply rules and carries no status block. The plugin
  holds no copy of it: it reads the `REMINDER` constant of
  [.agents/hooks/copilot/prompt-reminder/prompt_reminder.py](../.agents/hooks/copilot/prompt-reminder/prompt_reminder.py) at run time, from the
  hooks directory this project runs, and adds nothing when that file or that constant is not there. The reply rules
  themselves reach a root session's system prompt, on 1.x and Kilo Code through `experimental.chat.system.transform`
  and on 2.x through the session `context` hook, as step 3 of [GLOBAL_SETUP.md](GLOBAL_SETUP.md#step-3-the-always-on-instructions) describes.
- A session with a `parentID` gets the subagent text, `SUBAGENT_TEXT` in
  [.agents/plugin/hooks.js](../.agents/plugin/hooks.js), and never the reminder.
- A session the lookup cannot read gets neither.

[tools/tests/test_reminder_plugin.py](../tools/tests/test_reminder_plugin.py) holds the reminder the plugin reads equal
to the constant Python loads, and `SUBAGENT_TEXT` equal to the `SubagentStart` text. Live run 41255837007 found no
subagent text in a docs-architect child session on OpenCode 1.18.25 and Kilo Code 7.5.5, the gap the subagent text
closes. The subagent-write check in [sandbox-agent/README.md](../sandbox-agent/README.md) found the reminder in every
main-thread request and in no subagent request on OpenCode 1.18.25, OpenCode 2.0.28 and Kilo Code 7.5.5, measured on
2026-11-01, and none in a main-thread request with the plugin as it stood before.

What reaches a subagent is its own definition, the project's `AGENTS.md`, the gate on every tool call, and the
subagent text injected by wirings that reach a subagent, never the reminder. The reminder tells its
reader to delegate, and a subagent told that turns its own task away. The subagent text says the delegation and
no-write rules belong to the main thread and tells the subagent to do the work itself.
Claude Code and Codex inject the subagent text on
`SubagentStart` and Copilot on `subagentStart`, each as `additionalContext`. Claude Code carries the reminder on
`SessionStart` only. It is not wired on `UserPromptSubmit`, because Claude Code also runs that event on "A background
subagent reporting back to the session that started it" and on "A message another session sends to your main
conversation" ([hooks, UserPromptSubmit](https://code.claude.com/docs/en/hooks#userpromptsubmit), read 2026-12-30), so
the reminder would arrive on turns the user never typed. Its hooks reference names tool events as the ones that fire inside a
subagent, so the reminder is not expected to reach a Claude Code subagent. That last point is read from the reference
and not measured. Codex does run `UserPromptSubmit` for the message that starts a subagent: live run 36163866070
recorded the reminder in a docs-architect rollout, right after the subagent text. Its payload carries `agent_id` only
inside a subagent, per the input schema Codex 0.150.1 embeds, so the Codex reminder command prints nothing when the
payload holds an `"agent_id"` key. A Codex subagent spawned as a full-history fork (`fork_turns` `"all"`) still
carries the main thread's turns, its reminder included, as history the hooks never see: live run 41255837007 on Codex
0.166.0 recorded that reminder in a docs-architect rollout with `metadata.inherited_user_message` `true`, followed
by the subagent text and a Codex developer message that names everything before it as inherited parent context.
No hook can strip it, so the subagent text is what tells the subagent the main-thread rules are not its own. Copilot runs `userPromptTransformed` for the prompt that opens a subagent's session
too, and live run 36176881215 recorded the reminder appended to two of them. That payload carries only the subagent's
own `sessionId`, but Copilot CLI 1.0.81 puts the `subagentStart` text at the start of the subagent's `prompt`, so
`prompt_reminder.py` prints nothing for a prompt that opens with `PREFLIGHT for a subagent:`. A later prompt in the same
subagent session, such as a formatting block reason, carries neither marker nor agent id and still gets the reminder.

The line breaks and blank lines in both texts are part of the wording, so every wiring delivers real newlines to the
model. Claude Code prints plain text through `echo` with the newlines inside the single-quoted literal, which `sh`,
Git Bash and PowerShell all print unchanged. Codex and Copilot read JSON, so they carry `\n` escapes inside
`additionalContext`, printed by `printf '%s\n'` in a POSIX shell, because `dash` turns an `echo` argument's `\n` into a
raw newline that breaks the JSON, and by `echo` in PowerShell, which prints a single-quoted literal as written.
[.agents/hooks/copilot/prompt-reminder/prompt_reminder.py](../.agents/hooks/copilot/prompt-reminder/prompt_reminder.py) holds the text as a
string constant, which the OpenCode and Kilo Code plugin reads as well.

The markdown lint and the standards advisory below are the two hooks wired to a post-tool event, and the only two gated behind a single format rather than run on the runner surface. `markdown_lint_check.py` returns 0 before it even reads standard input unless it is called with `--format claude`, returns 0 for any tool other than `Edit`, `Write`, or `MultiEdit`, and returns 0 when `.agents/hooks/markdown-lint-check/_check_markdown.py` is missing. The rules ship inside `.agents/hooks/`, which every consumer pulls whole, so the lint runs in a consumer repository as it does here, and `tools/check-markdown.py` is only the runner CI calls. On OpenCode and on Kilo Code it does nothing at all. On Claude Code it reads the edited path from `tool_input.file_path`, checks that path against the lint scope (`README.md`, `AGENTS.md.example`, `docs/`, `.agents/skills/` and `subagents/`), runs `.agents/hooks/markdown-lint-check/_check_markdown.py` over that one file, and hands the violations back as `additionalContext`. It reports rather than denies, so it always returns 0 there too.

The same script also validates front matter on every `.agents/skills/*/SKILL.md` and `subagents/*.md` file it lints:
the block has to parse as YAML, `name` has to match the skill folder or the subagent file stem, and `description` has
to be a non-empty single-line string of at most 1024 characters. A skill's front matter may carry only `name`,
`description`, `license`, `compatibility` and `metadata`, and a description containing a colon followed by a space
has to be double-quoted, because GitHub Copilot refuses to load a manifest that breaks that rule.

It holds a skill folder to its layout as well. A `SKILL.md` stays at or under 4,500 characters with a description of at most 220, carries no "When to activate", "Related skills" or "Checklist" section, and keeps "When not to activate" to three one-line items that each name a skill or an agent in backticks. Every link in a skill file has to point at a file that exists, and a file under `references/`, directly or in a topic subfolder at any depth, has to be linked from its `SKILL.md`, and open with a Contents list that links its sections once it runs past 100 lines, each link matching the anchor GitHub makes from a heading of the same file. The reasons are under "Adding a new skill" in [CONTRIBUTING.md](../CONTRIBUTING.md).

The standards advisory is the second post-tool hook, and it follows the same shape for the same reason. [.agents/hooks/claude/standards-advisory-check/standards_advisory_check.py](../.agents/hooks/claude/standards-advisory-check/standards_advisory_check.py) returns 0 at once unless it is called with `--format claude` for `Edit`, `Write` or `MultiEdit`. It reads the text the tool wrote from the payload, `content`, `new_string` or every `edits[].new_string`, skips a line an edit only carried over from `old_string`, and reports four review rules the owner of a consumer project kept repeating: a `uses:` in YAML that is not a full 40-character commit SHA with a `# vX.Y.Z` comment, or a `runs-on` label ending in `-latest`; an image reference ending in `:latest` outside markdown; an `@Query`, `@NamedQuery` or `@NamedNativeQuery` annotation in Java or Kotlin; and a divider-banner comment in a test file. The findings go back as `additionalContext`, at most twenty with a count of the rest, and it always exits 0. It is advisory by design. The rules it checks belong to skills (`deployment-patterns`, `docker-patterns`, `springboot-patterns`, `tdd-workflow`) and to the standards checklist of `code-reviewer`, and a project can have a legitimate exception, such as the backup tooling the Specification rule allowlists, which a deny could not tell apart.

No other surface gets it, for the reason the markdown lint has none. Codex does have a post-tool event, and "PostToolUse runs after supported tools produce output, including Bash, apply_patch, MCP tool calls, and other local function tools", but in the same section "Bash and apply_patch use tool_input.command" ([Codex hooks, PostToolUse](https://developers.openai.com/codex/hooks)). A Codex file edit therefore arrives as `apply_patch` patch text, which neither hook parses. Both take the edited path from `tool_input.file_path`, and the advisory takes the written text from `content`, `new_string` or `edits`, so a patch gives them nothing to check. The Codex post-tool path is also not measured here, so neither hook is wired to it. GitHub Copilot's post-tool output does not reach the model. The OpenCode and Kilo Code runner has only `tool.execute.before`, where the file is not written yet and anything but exit 2 is thrown away, so a warning there would have to be a denial. It sits in `hooks/claude/` so that runner never starts it. The global install copies it with the rest of the directory and does not wire it, because Claude Code takes it as the `hook-standards-advisory-check` plugin, and only a project imported before the move to plugins still runs it from its own `.claude/settings.json`.

The formatting check blocks a reply that is already on screen. Claude Code shows the block reason to the model "as a
system reminder so it understands why it must continue" ([hooks](https://code.claude.com/docs/en/hooks)), and Codex
"automatically creates a new continuation prompt that acts as a new user prompt, using your `reason` as that prompt
text" ([hooks](https://learn.chatgpt.com/docs/hooks)). The reason lists what it found and asks for a normal corrected
reply with every violation fixed, in the shape the reply rules give a full reply. Every format uses that same wording for a reply on
screen. A subagent's reply is not on screen: it is the report its caller receives, and the subagent's next reply
replaces it. Live run 36176881215 recorded the cost on Copilot, where the corrected turn became the whole task result
and the main thread never read the subagent's report. A stop payload naming `SubagentStop`, or carrying `agent_id` or
Copilot's `agentId`, therefore gets a reason that asks for the whole report again as a normal corrected reply with
every violation fixed. None of the wiring this repository ships sends a subagent's reply to the check any more, because reply style is checked on the main thread only: Claude Code wires no `SubagentStop`, Codex's `Stop` and Copilot's `agentStop` are the main thread's events, and the OpenCode 2.x runner hands a child session no assistant text. The subagent reason stays for wiring a user adds by hand.

Where a surface can rewrite what the user sees, the hook fixes the mechanical markers itself and blocks only on what
is left. `fix_prose` turns a dash into a comma with clean spacing (a hyphen in a digit range such as `3-5`), strips
bold and italic, leaving code spans, fenced blocks, link targets and URLs exactly as
written. It works line by line, so a batch of whole lines comes out the same as the whole text. A semicolon joining
two clauses needs the sentence read, so it is never fixed, only reported.

Claude Code 2.1.152 and later runs `MessageDisplay` "while assistant message text is displayed", and "`displayContent`
replaces the displayed text on screen. Display-only: the transcript and what Claude sees keep the original"
([hooks](https://code.claude.com/docs/en/hooks)). The wiring calls `no_ai_markers_check.py --format claude --display`,
which prints the fixed batch as `displayContent` and prints nothing when there is nothing to fix. Interactive sessions
send a batch of newly completed lines at a time, and `claude -p` sends the whole message once. A fenced block can span
batches, so the fence still open after a batch is kept in a small file in the payload's `scratchpad_dir`, or in a
private `agent-standards-<user>` directory under the system temp directory when the payload names none, and the file
goes when the fence closes or the message ends. When neither place is usable, a later batch is shown unchanged rather
than risk rewriting code. The event cannot block and never fires for a subagent's messages.

The same state file records, under each `message_id`, the original text of every line the display fix changed, for
the newest 16 messages of the session. Its `Stop` wiring passes `--display-fixed`, which reads that record and runs
only the recorded lines through the fix before checking, then clears the record. The `Stop` payload names no message,
and the display's `message_id` "can't be correlated with transcript message ids", so the lines of every recorded
message in the session count. A line the display never fixed, and a reply with no record at all, because the display
hook is older than 2.1.152, failed, or could not write its file, is checked in full. The check therefore blocks only
on what the display could not fix, a semicolon or a bold run that spans lines, and never asks for a correction of a
slip the user did not see. Nothing is wired on `SubagentStop`. Measured on Claude Code 2.1.281 with `claude -p`: a
reply holding an em dash and a bold word was shown as `The plan is simple, delegate the work.`, `MessageDisplay` ran
before `Stop`, and the Stop hook stayed silent. Replaying the captured `Stop` payload once the record was gone
blocked on the em dash. Two `MessageDisplay` hooks on one message both received the original text and one replacement
was shown, never both.

OpenCode and Kilo Code store the fixed text part through `experimental.text.complete`, described above, so the
runner check at the next tool call reads the fixed text and blocks only on what remains. Codex has no display hook,
so its `Stop` keeps the full check.

GitHub Copilot has no display hook for the main agent either, so `agentStop` runs the full check. Its payload names
only `transcriptPath`, and the hook reads the newest `assistant.message` event with text from that file. GitHub does
not document the transcript format, so a line the parser does not recognise is skipped and a file it cannot read
allows. A block "forces another agent turn using `reason` as the prompt" ([hooks
reference](https://docs.github.com/en/copilot/reference/hooks-reference)). The same page lists `stop_hook_active` in
the camelCase `agentStop` payload, "true when this turn was already forced to continue by a prior "block" decision
from this hook", and the hook also accepts the camelCase spelling `stopHookActive` in case a payload uses it. Neither
flag is trusted to arrive: the hook keeps a counter of blocks in a row per session, in a
`no-ai-markers-stop-<session>.json` file beside the display state, allows the next stop after a block, and resets the
counter whenever a stop is allowed. A payload with no session id cannot be counted and blocks as before, which the
agent's own override bounds: "After 8 consecutive `block` continuations, the CLI overrides the hook and ends the turn
anyway". Claude Code documents the same cap of 8 for its `Stop`.

On Claude Code the check reads the reply from the `Stop` payload, where "The `last_assistant_message` field contains the text content of Claude's final response", and falls back to the transcript only when that field is missing or not text. It allows every stop that carries `stop_hook_active`, which "is `true` when Claude Code is already continuing as a result of a stop hook" ([hooks, Stop input](https://code.claude.com/docs/en/hooks#stop-input), read 2026-12-30), and a turn that ended with no text, because the reply rules have the main thread stay silent while background work runs. `task_list_sync.py` guards its own `Stop` the same way: it allows a stop that carries `stop_hook_active`, and a stop with no text while the payload's `background_tasks` list is not empty, so a silent turn is never forced to report an open task. The same section documents that field: "Stop hooks receive `stop_hook_active`, `last_assistant_message`, `background_tasks`, and `session_crons`", and "The `background_tasks` and `session_crons` arrays let hooks distinguish "session is done" from "session is paused waiting for background work to wake it back up". Both arrays are present when the task registry is reachable and are empty when nothing is in flight or scheduled." A payload without the list, such as one from another agent, never gets the exemption.

The Copilot CLI also runs the hooks a project wires in `.claude/settings.json`. This repository wires none there any more, because Claude Code takes every hook as a plugin, so the rest of this section holds for a project that keeps such a wiring of its own, and whether the CLI runs a Claude Code hook plugin is not measured. The JetBrains plugin does not: its bundled agent
hardcodes `.github/hooks/**/*.json` and rejects PascalCase event names. Measured on Copilot CLI 1.0.81 in the sandbox
image, the CLI maps its own tool names to Claude's (`create` reaches the hook as `Write`) and hands the gate a
Claude-shaped payload (`hook_event_name`, `session_id`, an ISO `timestamp`, `cwd`, `tool_name`, `tool_input`) that
carries no `agent_id` for a subagent and a main thread alike. Read as Claude Code's, that absence named every caller
the main thread, so live run 36155485254 denied the docs-architect subagent's own write under Rule A. The CLI sets
`COPILOT_CLI=1` in the hook's environment, and the gate reads a claude-format call carrying it, and no
`transcript_path`, as an unknown caller, the same verdict
[.github/hooks/preflight.json](../.github/hooks/preflight.json) gets. Claude Code always sends `transcript_path` and
the Copilot CLI does not, so a Claude Code session that inherited the variable from a Copilot shell stays identified.
The Claude matcher is not widened to Copilot's tool names, because the CLI reads both files and the gate already runs
twice on every mapped tool call. `SubagentStart` takes no matcher, and the reference accepts a PascalCase event name
in its "VS Code compatible format", so the CLI may deliver the subagent text twice, once from each file. The text is
identical, and this is not measured.

A PascalCase `Stop` in `.claude/settings.json` gets the "VS Code compatible" payload, which the reference lists as
`hook_event_name`, `session_id`, `timestamp` ("ISO 8601 timestamp"), `cwd`, `transcript_path`, `stop_reason` and
`stop_hook_active`. Claude Code's own `Stop` carries `last_assistant_message` and `permission_mode` and neither
`stop_reason` nor `timestamp`. The claude format stays silent only when all three differences agree (`stop_reason`
present, `timestamp` a string, no `last_assistant_message`), because `stop_reason` alone is one field Claude Code
could add in any release, and a payload that matches only partly is checked, which at worst checks a reply twice. The
CLI therefore checks a reply once, from `agentStop`, which the reference describes as firing when "The main agent finishes a turn". The borrowed `SubagentStop` is gone with the Claude wiring, so the CLI checks no subagent's reply. Copilot is not installed where this was written, so this path is verified against
the reference and the unit tests only.

On Claude Code every hook is a plugin of the marketplace: its `wiring` in [tools/plugins.yaml](../tools/plugins.yaml)
becomes the `hooks` of its `hook-<name>` entry, each command starts in `${CLAUDE_PROJECT_DIR}` and runs the script
from `${CLAUDE_PLUGIN_ROOT}`, and a project switches the plugins on in its `.claude/settings.json` and wires no hook
there. The quotes and the measurements are under "Wiring details per surface" in
[agent-compatibility.md](agent-compatibility.md).

Claude Code and Codex run every matching hook from every configuration layer, so a user-level install from
[GLOBAL_SETUP.md](GLOBAL_SETUP.md), the Codex hooks file or a Claude Code hook plugin with the user scope, and a project wiring would both block the same reply with the same reason. In the
`claude`, `codex` and `copilot` formats a copy of `no_ai_markers_check.py` whose own resolved path lies outside the
project stays silent when the project already wires the check on the same event. The project is `CLAUDE_PROJECT_DIR` on
Claude Code, otherwise the payload's `cwd` walked up to the nearest directory holding `.git`. The files read are
`.claude/settings.json` and `.claude/settings.local.json` for Claude Code, `.codex/config.toml` and `.codex/hooks.json`
for Codex, every `.github/hooks/*.json` for Copilot, and the event is the payload's `hook_event_name`, or `agentStop`
for a Copilot payload that names none. The same rule keeps a user-level `MessageDisplay` copy silent where the project
wires its own. A copy inside the project always checks. A project directory that cannot be found or a wiring file that
cannot be read leaves the check running, because a double block is better than none.

---

### A third hook, end to end

```python
#!/usr/bin/env python3
"""Blocks a Bash call that pipes a remote script straight into a shell."""

import json
import sys

HOOK_ORDER = 30

REASON = "PREFLIGHT: piping a downloaded script into a shell is not allowed. Fetch it, read it, then run it."


def main(argv):
    try:
        if "--format" not in argv:
            return 0

        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace") or "{}")

        if payload.get("tool_name", "").lower() not in ("bash", "shell"):
            return 0

        command = payload.get("tool_input", {}).get("command", "")

        if "curl" not in command or "| sh" not in command:
            return 0

        sys.stderr.buffer.write(REASON.encode("utf-8"))
        sys.stderr.buffer.flush()

        return 2
    except Exception:
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
```

Drop that file into [.agents/hooks/](../.agents/hooks/) and it is live on the next tool call.
