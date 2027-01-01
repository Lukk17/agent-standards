// Generic hook runner for OpenCode 1.x, OpenCode 2.x and Kilo Code. A global
// copy stands down when the project ships its own plugin: it registers no hooks
// so the project copy runs the gate exactly once.
//
// One default export serves all three loaders: { id, server, setup }. OpenCode
// 1.x and Kilo Code call `server` and read the hooks object it returns. OpenCode
// 2.x calls `setup` with its own context and registers through
// ctx.tool.hook("execute.before"). Declare the plugin by its directory, so
// index.js beside this file is what a loader resolves.
//
// No runtime can block a reply from completing, so every check rides the only
// blocking channel they have: throwing from the tool hook aborts the tool call
// and surfaces the message to the model. OpenCode 2.x has no hook on a
// finished reply at all, so there the formatting check sees the reply only
// when the next tool call starts, and a reply with no tool call after it is
// never checked.
//
// This file holds no rules. It discovers every hook in the project's own
// .opencode/hooks/<hook>/ or .agents/hooks/<hook>/, the first of the two that
// exists, or in the user's ~/.config/agents/hooks/<hook>/ when the project has none,
// runs them in declared order against one envelope, and turns the first exit
// code 2 into a thrown Error. Adding a hook needs no edit here. The contract a
// hook must follow is documented at
// https://github.com/Lukk17/agent-standards/blob/master/docs/hooks-contract.md.
//
// On OpenCode 1.x and Kilo Code it hands every finished text part through
// experimental.text.complete to the hooks that declare HOOK_TEXT_EVENT, so a
// hook can store a fixed version of it. That is the one event whose stdout
// counts.
//
// Reply style is for the main thread only, on every runtime. A session placed
// as a subagent, a child whose parentID is set, gets no text rewrite and hands
// the hooks no assistant text, so no reply check can block it. A session that
// could not be placed keeps both, and the gate runs for every session.
//
// The main thread gets the reply rules on every model request, through
// experimental.chat.system.transform on 1.x and Kilo Code and the session
// context hook on 2.x, unless the request carries them already, as a file the
// runtime loaded itself or as the generated block in the shared AGENTS.md.
//
// Every session the plugin can place gets one per-prompt text, on every user
// message (chat.message on 1.x and Kilo Code) and on every model request (the
// session context hook on 2.x). A root session gets the main-thread reminder,
// read from the REMINDER constant of copilot/prompt-reminder/prompt_reminder.py beside the
// hooks this project runs, the same text Codex and Copilot inject on every
// prompt. A child session gets SUBAGENT_TEXT, the same words Claude Code, Codex
// and Copilot inject on their subagent-start events, and never the reminder,
// which tells its reader to delegate. A session that could not be placed gets
// neither.
//
// Imports nothing from @opencode-ai/plugin or @kilocode/plugin so one file
// serves both runtimes.

import { spawn } from "node:child_process"
import { randomBytes } from "node:crypto"
import { existsSync, lstatSync, readdirSync, readFileSync, realpathSync, statSync } from "node:fs"
import { homedir } from "node:os"
import { dirname, isAbsolute, join, posix, relative, resolve, sep, win32 } from "node:path"
import { fileURLToPath } from "node:url"

// Tried in this order, the way every other wiring resolves its interpreter:
// Debian and Ubuntu ship no `python`, the python.org Windows installer ships no
// `python3`, and a Windows Store alias of either name can exist and run nothing.
const PYTHON_CANDIDATES = ["python3", "python"]
// The extensions cmd.exe tries when PATHEXT is unset.
const DEFAULT_PATHEXT = ".COM;.EXE;.BAT;.CMD"
// A drive letter with a separator, or a UNC path. `\x` and `C:x` are relative
// to the current drive or to that drive's current folder.
const WINDOWS_ABSOLUTE = /^(?:[A-Za-z]:[\\/]|[\\/]{2}[^\\/])/
// The probe prints the interpreter's own path and its version on two lines. Its
// code holds one space, so the cmd.exe line a shim runs through quotes it, and
// it holds no quote and no character cmd.exe reads inside quotes, so it reaches
// Python unchanged through a .bat or .cmd shim such as pyenv-win's.
const PROBE_CODE = "import sys;sys.stdout.write(sys.executable+chr(10)+str(sys.hexversion))"
const PROBE = ["-c", PROBE_CODE]
// Python 3.9.0, the oldest Python the hooks run on, as sys.hexversion counts.
// /usr/bin/python3 on macOS is 3.9.
const PYTHON_FLOOR_HEXVERSION = 0x030900f0
// A batch file, which Node spawns only through cmd.exe.
const SHIM = /\.(?:bat|cmd)$/i
// -S skips site initialisation and -E ignores the PYTHON* environment, which
// takes a measurable slice off the interpreter start the runner pays on every
// tool call. Every hook here is stdlib only, so neither flag costs it anything.
const PYTHON_FLAGS = ["-S", "-E"]
// The project folders this plugin reads its files from, in the order they are
// tried: .opencode, where a project that runs only OpenCode 2.x keeps every
// file OpenCode reads, then .agents, the folder every agent shares. Each entry
// also names where that folder keeps the project's copy of this plugin.
// AGENTS_FOLDER is the only one OpenCode 1.x and Kilo Code load a plugin from.
const AGENTS_FOLDER = { folder: ".agents", plugin: join("plugin", "hooks.js") }
const PROJECT_FOLDERS = [
  { folder: ".opencode", plugin: join("plugins", "agent-standards", "hooks.js") },
  AGENTS_FOLDER,
]
const HOOKS_NAME = "hooks"
// What marks a project root outside git: the folder of a project plugin copy
// or a project hooks directory in any PROJECT_FOLDERS entry, or the
// configuration file every runtime here loads, at the root or inside .opencode,
// where a project that keeps every OpenCode file there holds it.
const PROJECT_MARKERS = [
  ...PROJECT_FOLDERS.flatMap(({ folder, plugin }) => [join(folder, dirname(plugin)), join(folder, HOOKS_NAME)]),
  join(".opencode", "opencode.json"),
  "opencode.json",
]
// Where the global install in docs/GLOBAL_SETUP.md keeps the hooks, under the
// home directory.
const GLOBAL_HOOKS_DIR = join(".config", "agents", "hooks")
const PLUGIN_ID = "agent-standards.preflight"
const REPLY_RULES_NAME = "reply-rules.md"
const REPLY_RULES = join("instructions", REPLY_RULES_NAME)
// The line 2.x puts above the text of each instruction file it loads.
const RULES_HEADER = "Instructions from: "
// The markers around the reply rules block the updater in global/bin writes
// into the shared AGENTS.md. tools/tests/test_reply_rules_copies.py holds them
// equal to the updater's.
const RULES_BEGIN =
  "<!-- BEGIN agent-standards reply rules, generated from .agents/instructions/reply-rules.md, edit that file and run the updater -->"
const RULES_END = "<!-- END agent-standards reply rules -->"
// The request option OpenCode 2.x's Claude Agent provider writes, in its own
// context hook that runs before this plugin's, as one string: the text of each
// system part after the first, or of each of its instruction sources, joined by
// a blank line. That provider sends this string to the model in place of the
// system parts.
const CLAUDE_INSTRUCTIONS_OPTION = "claudeCodeInstructions"
// A project that deliberately runs without the user's global hooks holds this
// file in any of its project folders. Only its presence counts, and it never
// switches off hooks the project ships in its own hooks directory.
const OPT_OUT = "no-global-hooks"

// The path of `relative` inside each project folder of `root`, in the order
// PROJECT_FOLDERS tries them.
const projectPaths = (root, relative) => PROJECT_FOLDERS.map(({ folder }) => join(root, folder, relative))

// The subagent text, word for word the SUBAGENT_TEXT of the Claude Code hook
// .agents/hooks/claude/subagent-reminder/subagent_reminder.py.
// tools/tests/test_reminder_plugin.py compares the two.
const SUBAGENT_TEXT =
  "PREFLIGHT for a subagent: you are a subagent, and the main thread delegated this task to you. " +
  "Do the work yourself with your own tools and load the skills your definition names. " +
  "The rules that the main thread must delegate and may not write files apply to the main thread only, " +
  "so do not hand this task on and do not refuse it for that reason. " +
  "The preflight gate still checks every tool call you make. " +
  "Report back what you changed and how you verified it."

// Where the main-thread reminder is read from, under the hooks directory, and
// the shape its constant is written in: one parenthesised run of plain
// double-quoted literals, whose only escape is \n for a line break of the
// status block. Anything else yields no reminder.
// tools/tests/test_reminder_plugin.py holds what this reads equal to the
// constant Python loads.
const REMINDER_HOOK = join("copilot", "prompt-reminder", "prompt_reminder.py")
const REMINDER_CONSTANT = /^REMINDER = \(\n((?:[ \t]+"(?:[^"\\\n]|\\n)*"\n)+)\)$/m
const REMINDER_LITERAL = /"((?:[^"\\\n]|\\n)*)"/g
const REMINDER_LINE_BREAK = /\\n/g

const PART_PREFIX = "prt_"
const PART_RANDOM_CHARS = 14
const BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

const CONTRACT = 3
const EVENT = "tool.execute.before"
const MESSAGE_EVENT = "chat.message"
// The 1.x and Kilo Code hook that hands a plugin the system prompt of a model
// request as `output.system`, an array of strings, with `input.sessionID`.
// Measured in the source of OpenCode 1.19.6 and Kilo Code 7.9.0,
// packages/opencode/src/session/llm/request.ts.
const SYSTEM_EVENT = "experimental.chat.system.transform"
const TEXT_EVENT = "experimental.text.complete"
const TODO_EVENT = "todo.updated"

const DEFAULT_ORDER = 100
const ORDER_RE = /^HOOK_ORDER\s*=\s*(\d+)\s*$/m
const TEXT_RE = /^HOOK_TEXT_EVENT\s*=\s*True\s*$/m
const HEAD_CHARS = 16384

const TIMEOUT_MS = 10000
const SESSION_CAP = 64
const MESSAGE_WINDOW = 8

// Reading the file is load bearing twice over. It yields the declared order and
// whether the hook takes the text event, and it proves the file can be opened
// at all: Python exits 2 when it cannot open the script it was handed, which
// would otherwise read as a denial. A hook that cannot be read here is dropped
// rather than run.
const inspect = (name, path) => {
  let head = ""

  try {
    head = readFileSync(path, "utf8").slice(0, HEAD_CHARS)
  } catch {
    return null
  }

  const match = ORDER_RE.exec(head)

  return { name, path, order: match ? Number(match[1]) : DEFAULT_ORDER, text: TEXT_RE.test(head) }
}

const isDirectory = (path) => {
  try {
    return statSync(path).isDirectory()
  } catch {
    return false
  }
}

// The directory whose hooks serve this project. The project's own hooks
// directory, .opencode/hooks/ and then .agents/hooks/, wins whenever it exists,
// even empty. Without one, the hooks the global install in docs/GLOBAL_SETUP.md
// puts under ~/.config/agents/hooks/ serve it, unless the project opted out,
// which leaves it with none. Resolved on every call, like the directory
// listing, so either change takes effect without a restart.
const hooksDirectory = (root) => {
  const own = projectPaths(root, HOOKS_NAME).find(isDirectory)

  if (own) return own
  if (projectPaths(root, OPT_OUT).some((path) => existsSync(path))) return null

  try {
    const home = homedir()

    return home ? join(home, GLOBAL_HOOKS_DIR) : null
  } catch {
    return null
  }
}

// The rules file the gate's starter preflight_gate.py imports from beside
// itself. It is a module, never a hook, so it is skipped by name.
const IMPORTED_MODULES = new Set(["gate_rules.py"])

// The hook scripts directly in one directory: every *.py file whose name
// starts with neither "_", which marks a helper module, nor ".", and is not
// one of IMPORTED_MODULES.
const scriptsIn = (dir) => {
  let entries = []

  try {
    entries = readdirSync(dir, { withFileTypes: true })
  } catch {
    return []
  }

  return entries
    .filter((entry) => !entry.isDirectory())
    .map((entry) => entry.name)
    .filter((name) => name.endsWith(".py") && !name.startsWith("_") && !name.startsWith("."))
    .filter((name) => !IMPORTED_MODULES.has(name))
    .map((name) => inspect(name, join(dir, name)))
}

// Each hook sits in its own folder, <hooks>/<hook>/<script>.py, so the runner
// reads every folder of the hooks directory one level down, and a script left
// directly in the hooks directory too. The folders of hooks only one other
// agent runs, AGENT_ONLY_FOLDERS, are skipped by name, so a script in them is
// never run here at any depth.
const AGENT_ONLY_FOLDERS = new Set(["claude", "copilot"])

//
// Re-read on every call so a hook dropped into the directory mid-session is
// picked up without a restart. A missing or unreadable directory yields no
// hooks, which allows the call.
//
// Order is declared by the hook, never taken from the filesystem. A hook that
// declares nothing sorts at DEFAULT_ORDER, and equal orders fall back to the
// file name so the sequence stays stable.
const discover = (root) => {
  const dir = hooksDirectory(root)
  let entries = []

  if (!dir) return []

  try {
    entries = readdirSync(dir, { withFileTypes: true })
  } catch {
    return []
  }

  const folders = entries
    .filter((entry) => entry.isDirectory() && !entry.name.startsWith(".") && !AGENT_ONLY_FOLDERS.has(entry.name))
    .map((entry) => join(dir, entry.name))
  const hooks = [dir, ...folders].flatMap(scriptsIn).filter(Boolean)

  hooks.sort((a, b) => a.order - b.order || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))

  return hooks
}

// Hooks are always run through the interpreter, so neither the executable bit
// nor the shebang matters. Any failure to spawn is an allow, and so is a hook
// still running at TIMEOUT_MS, which is killed.
//
// The spawn is asynchronous with its own timer on purpose. spawnSync under the
// Bun runtime both tools ship on Windows returned ETIMEDOUT within 100 ms on
// most calls after the first, which skipped the gate without a trace.
const run = (python, root, hook, input) => execute(python, [...PYTHON_FLAGS, hook.path, "--format", "plain"], root, input)

const execute = (command, args, root, input, verbatim = false) =>
  new Promise((resolve) => {
    let child = null
    let stdout = ""
    let stderr = ""
    let settled = false
    let timer = null

    const finish = (result) => {
      if (settled) return

      settled = true
      clearTimeout(timer)
      resolve(result)
    }

    try {
      child = spawn(command, args, {
        cwd: root,
        stdio: ["pipe", "pipe", "pipe"],
        windowsHide: true,
        windowsVerbatimArguments: verbatim,
      })
    } catch {
      finish(null)
      return
    }

    timer = setTimeout(() => {
      try {
        child.kill()
      } catch {
        // The timeout allows whether or not the kill lands.
      }

      finish(null)
    }, TIMEOUT_MS)

    child.on("error", () => finish(null))
    child.on("close", (status) => finish({ status, stdout, stderr }))
    child.stdout?.setEncoding("utf8")
    child.stdout?.on("data", (chunk) => {
      stdout += chunk
    })
    child.stderr?.setEncoding("utf8")
    child.stderr?.on("data", (chunk) => {
      stderr += chunk
    })
    child.stdin?.on("error", () => {})
    child.stdin?.end(input, "utf8")
  })

// Whether `folder` is `project` or sits below it, compared as written, without
// case on Windows.
const within = (paths, project, folder) => {
  const path = paths.relative(project, paths.resolve(folder))

  return path === "" || (path !== ".." && !path.startsWith(".." + paths.sep) && !paths.isAbsolute(path))
}

const extensionsOf = (pathext) => {
  const listed = String(pathext || "")
    .split(";")
    .filter((extension) => extension.length > 1 && extension.startsWith("."))

  return listed.length > 0 ? listed : DEFAULT_PATHEXT.split(";")
}

// Every absolute path an interpreter may sit at, in the order they are tried:
// each name of PYTHON_CANDIDATES in turn, through every PATH folder in order,
// with every PATHEXT extension in order on Windows. Only absolute folders
// outside the project root count. An empty, "." or other relative entry, which
// the spawn resolves against its working folder, the project root, is skipped,
// and the working folder itself is never searched, which a bare name on
// Windows searches first. Pure, so the Windows rules run under test anywhere.
export const interpreterPaths = ({ platform, path, pathext, root } = {}) => {
  const windows = platform === "win32"
  const paths = windows ? win32 : posix
  const absolute = windows ? (folder) => WINDOWS_ABSOLUTE.test(folder) : (folder) => posix.isAbsolute(folder)
  const extensions = windows ? extensionsOf(pathext) : [""]
  const project = typeof root === "string" && root ? paths.resolve(root) : null
  const folders = String(path ?? "")
    .split(paths.delimiter)
    .map((entry) => (windows ? entry.replace(/^"(.*)"$/, "$1") : entry))
    .filter((folder) => folder && absolute(folder) && !(project && within(paths, project, folder)))

  return PYTHON_CANDIDATES.flatMap((name) =>
    folders.flatMap((folder) => extensions.map((extension) => paths.join(folder, name + extension))),
  )
}

// One variable of this process's environment. Windows names are matched
// without case, so `Path` counts as PATH on either runtime.
const environment = (name) => {
  if (process.platform !== "win32") return process.env[name]

  const key = Object.keys(process.env).find((candidate) => candidate.toUpperCase() === name)

  return key === undefined ? undefined : process.env[key]
}

const isFile = (path) => {
  try {
    return statSync(path).isFile()
  } catch {
    return false
  }
}

// Whether anything sits at `path` that is not a folder. The entry is read
// without following it, because a Windows app execution alias, the way the
// Store's Python is reached, is a reparse point that stat cannot follow. That
// it runs is decided by running it.
const present = (path) => {
  try {
    return !lstatSync(path).isDirectory()
  } catch {
    return false
  }
}

// cmd.exe by its absolute path, because a bare name is looked for in the
// working folder, the project root, first.
const commandProcessor = () => {
  const named = environment("COMSPEC")

  if (named && WINDOWS_ABSOLUTE.test(named)) return named

  return win32.join(environment("SYSTEMROOT") || "C:\\Windows", "System32", "cmd.exe")
}

// The probe's answer as the interpreter to run hooks with, or null when it is
// no answer from a Python at least as new as the floor. The answer is read from
// its last two lines that hold anything, because a shim may print its own lines
// first. A shim answers with the interpreter it starts, which then runs every
// hook directly, unless that interpreter sits inside the project root, which
// the project could have planted.
export const interpreterFromProbe = (candidate, result, platform = process.platform, root = null) => {
  if (result?.status !== 0 || typeof result.stdout !== "string") return null

  const lines = result.stdout.split("\n").map((line) => line.trim()).filter((line) => line)
  const [executable = "", version = ""] = lines.slice(-2)

  if (!/^\d+$/.test(version) || Number(version) < PYTHON_FLOOR_HEXVERSION) return null

  if (!(platform === "win32" && SHIM.test(candidate))) return candidate

  if (!WINDOWS_ABSOLUTE.test(executable) || SHIM.test(executable)) return null

  const project = typeof root === "string" && root ? win32.resolve(root) : null

  return project && within(win32, project, executable) ? null : executable
}

// The probe of one candidate: run directly, or through cmd.exe for a shim,
// which Node refuses to spawn on its own. The candidate comes from an absolute
// PATH folder outside the project, and the quoted probe code holds no
// character cmd.exe reads inside quotes, so the command line carries nothing a
// project controls and Python gets the code as one argument.
const probe = (candidate, root) => {
  if (!(process.platform === "win32" && SHIM.test(candidate))) return execute(candidate, [...PYTHON_FLAGS, ...PROBE], root, "")

  const line = ['"' + candidate + '"', ...PYTHON_FLAGS, "-c", '"' + PROBE_CODE + '"'].join(" ")

  return execute(commandProcessor(), ["/d", "/s", "/c", '"' + line + '"'], root, "", true)
}

// The first interpreter that runs the probe and answers it, or null when none
// does, which runs no hook and so allows. Only an interpreter that answered is
// kept for the life of the plugin, so a probe that failed under load is tried
// again on the next call.
let interpreter = null

const candidatesFor = (root) => {
  try {
    return interpreterPaths({
      platform: process.platform,
      path: environment("PATH"),
      pathext: environment("PATHEXT"),
      root,
    }).filter(present)
  } catch {
    return []
  }
}

const resolvePython = async (root) => {
  if (interpreter) return interpreter

  for (const candidate of candidatesFor(root)) {
    const found = interpreterFromProbe(candidate, await probe(candidate, root), process.platform, root)

    if (found) {
      interpreter = found

      return interpreter
    }
  }

  return null
}

// Whether a hook's stderr is the one line Python writes when it cannot open the
// script at `path` it was handed, from pymain_run_file in CPython's
// Modules/main.c from 3.9 on: "<interpreter>: can't open file '<path>': [Errno
// <n>] <reason>", the path as written up to 3.13 and as Python's repr, with its
// backslashes doubled, from 3.14. The interpreter is the absolute path the
// process was started by, which a shim or launcher can change, so only its
// being absolute is checked, and no hook's reason starts with one. Pure, so the
// Windows spelling runs under test anywhere.
export const couldNotOpen = (stderr, path, platform = process.platform) => {
  if (typeof stderr !== "string" || typeof path !== "string" || !path) return false

  const line = stderr.replace(/\r?\n$/, "")

  if (/[\r\n]/.test(line)) return false

  const absolute = platform === "win32" ? (text) => WINDOWS_ABSOLUTE.test(text) : (text) => posix.isAbsolute(text)

  return [path, path.replaceAll("\\", "\\\\")].some((spelled) => {
    const head = ": can't open file '" + spelled + "': [Errno "
    const at = line.indexOf(head)

    return at > 0 && absolute(line.slice(0, at)) && /^\d+\] /.test(line.slice(at + head.length))
  })
}

// Exit code 2 is the only denial. Everything else, including a crash, a signal
// or a timeout, allows. So does the exit 2 of a Python that could not open the
// hook, which inspect() cannot rule out: the file can go between the listing
// and the run, and Windows can let this process read a file Python may not.
const denial = (result, hook) => {
  if (result?.status !== 2 || couldNotOpen(result.stderr, hook.path)) return ""

  return result.stderr?.trim() || "Blocked by " + hook.name + "."
}

// A text event cannot be denied, so only a clean exit counts, and only when it
// printed one JSON object whose `text` is a string. Anything else keeps the text.
const rewrite = (result) => {
  if (result?.status !== 0 || !result.stdout?.trim()) return null

  try {
    const answer = JSON.parse(result.stdout)

    return typeof answer?.text === "string" ? answer.text : null
  } catch {
    return null
  }
}

// Only a hook that declares HOOK_TEXT_EVENT sees the text, so a finished part
// costs no interpreter start for a hook that would ignore it. Each sees the text
// the previous one left, in the same declared order as a tool call. The envelope
// names no agent and no caller, which every hook already reads as unknown. A part
// from a session placed as a subagent is left as written, because nobody reads
// its reply style. `place` is asked only once a hook would run, so a project
// with no text hook makes no session round trip.
const completeText = async (root, text, place) => {
  const hooks = discover(root).filter((hook) => hook.text)

  if (hooks.length === 0) return text
  if ((await place()) === true) return text

  const python = await resolvePython(root)

  if (!python) return text

  let current = text

  for (const hook of hooks) {
    const envelope = JSON.stringify({
      contract: CONTRACT,
      event: TEXT_EVENT,
      tool_name: "",
      tool_input: {},
      agent_type: "",
      assistant_text: "",
      text: current,
      cwd: root,
    })
    const rewritten = rewrite(await run(python, root, hook, envelope))

    if (rewritten !== null) current = rewritten
  }

  return current
}

// The newest `limit` messages of the session, oldest first, or every message
// when no limit is given, or null when the lookup failed.
// client.session.messages({ path: { id }, query: { limit } }) resolves to
// { info, parts }[], bare or wrapped in { data } depending on the client's
// responseStyle.
const fetchMessages = async (client, sessionID, limit) => {
  try {
    const request = { path: { id: sessionID }, ...(limit ? { query: { limit } } : {}) }
    const reply = await client?.session?.messages?.(request)
    const messages = Array.isArray(reply) ? reply : reply?.data

    return Array.isArray(messages) ? messages : null
  } catch {
    return null
  }
}

// Enough of the session to name the agent and read the newest assistant prose.
// The newest MESSAGE_WINDOW messages answer both on almost every call, so the
// whole history is fetched only when that window is full and still misses one
// of them, which keeps both answers exactly what the full history gives.
const sessionMessages = async (client, sessionID) => {
  if (!sessionID) return null

  const recent = await fetchMessages(client, sessionID, MESSAGE_WINDOW)

  if (recent === null || recent.length < MESSAGE_WINDOW) return recent
  if (agentName(recent) && lastAssistantText(recent)) return recent

  return fetchMessages(client, sessionID)
}

// true for a child session, false for a root session, null when the session
// could not be read. Only a session object naming this very id counts, so an
// error body or an empty reply is never mistaken for a root session.
const lookupSubagent = async (client, sessionID) => {
  if (!sessionID) return null

  try {
    const reply = await client?.session?.get?.({ path: { id: sessionID } })
    const session = reply?.id === undefined ? reply?.data : reply

    if (session?.id !== sessionID) return null

    return typeof session.parentID === "string" && session.parentID !== ""
  } catch {
    return null
  }
}

// A session's parent never changes, so a definite answer is kept for the life
// of the plugin and a failed lookup is retried on the next call.
const placeSession = async (client, placed, sessionID) => {
  if (placed.has(sessionID)) return placed.get(sessionID)

  const subagent = await lookupSubagent(client, sessionID)

  if (subagent !== null) {
    if (placed.size >= SESSION_CAP) placed.clear()
    placed.set(sessionID, subagent)
  }

  return subagent
}

// The agent acting in the session: the newest message that names one. A user
// message carries it as `agent`, an assistant message as `agent` or `mode`.
const agentName = (messages) => {
  for (let i = (messages?.length ?? 0) - 1; i >= 0; i--) {
    const info = messages[i]?.info
    const name = [info?.agent, info?.mode].find((value) => typeof value === "string" && value.trim())

    if (name) return name.trim()
  }

  return ""
}

// Newest assistant prose in the session, or "" when there is none yet.
const lastAssistantText = (messages) => {
  for (let i = (messages?.length ?? 0) - 1; i >= 0; i--) {
    const entry = messages[i]

    if (entry?.info?.role !== "assistant") continue

    const text = (entry.parts ?? [])
      .filter((part) => part?.type === "text" && typeof part.text === "string")
      .map((part) => part.text)
      .join("\n")

    if (text.trim()) return text
  }

  return ""
}

// Each distinct text is delivered to the hooks once per session, so a run of
// tool calls after one message does not block twice on prose the model cannot
// change mid-turn.
const freshAssistantText = (messages, seen, sessionID) => {
  if (!sessionID) return ""

  const text = lastAssistantText(messages)

  if (!text || seen.get(sessionID) === text) return ""

  if (seen.size >= SESSION_CAP) seen.clear()
  seen.set(sessionID, text)

  return text
}

// A part id in the runtime's own ascending shape: prefix, 12 hex digits of
// millisecond time and a per-millisecond counter, then random base62.
let lastStamp = 0
let stampCounter = 0

const partID = () => {
  const now = Date.now()

  if (now !== lastStamp) {
    lastStamp = now
    stampCounter = 0
  }

  stampCounter++

  const time = (BigInt(now) * 0x1000n + BigInt(stampCounter)).toString(16).padStart(12, "0").slice(-12)
  const random = Array.from(randomBytes(PART_RANDOM_CHARS), (byte) => BASE62[byte % 62]).join("")

  return PART_PREFIX + time + random
}

// The main-thread reminder, or "" when the hooks directory holds no
// copilot/prompt-reminder/prompt_reminder.py or its constant is not in the expected shape.
// Re-read on every call, like the hooks, so an update lands without a restart.
const mainReminder = (root) => {
  const dir = hooksDirectory(root)

  if (!dir) return ""

  try {
    const source = readFileSync(join(dir, REMINDER_HOOK), "utf8").replace(/\r\n/g, "\n")
    const match = REMINDER_CONSTANT.exec(source)

    if (!match) return ""

    const written = Array.from(match[1].matchAll(REMINDER_LITERAL), (literal) => literal[1]).join("")

    return written.replace(REMINDER_LINE_BREAK, "\n")
  } catch {
    return ""
  }
}

// The per-prompt text for a placed session: SUBAGENT_TEXT for a child session,
// the main-thread reminder for a root session, "" for a session that could not
// be placed or a root session with no reminder to read.
const promptText = async (root, place, sessionID) => {
  const subagent = await place(sessionID)

  if (subagent === true) return SUBAGENT_TEXT
  if (subagent === false) return mainReminder(root)

  return ""
}

// Adds the per-prompt text as a synthetic text part to a user message. The
// runtime saves the parts after the handler returns and sends every text part
// that is not `ignored` to the model, and a synthetic part stays out of the
// visible transcript. A message that already carries the text, or that the
// part cannot be tied to, gets nothing.
const remind = async (root, input, output, place) => {
  const parts = output?.parts
  const sessionID = output?.message?.sessionID || input?.sessionID
  const messageID = output?.message?.id || input?.messageID

  if (!Array.isArray(parts) || !sessionID || !messageID) return

  const text = await promptText(root, place, sessionID)

  if (!text) return
  if (parts.some((part) => part?.type === "text" && part.text === text)) return

  parts.push({ id: partID(), sessionID, messageID, type: "text", text, synthetic: true })
}

// Inside a git repository `worktree` is the project root and `directory` only
// the session's start folder, a subdirectory whenever the runtime was started
// deeper in the tree. Anchoring on the root is what keeps the project's hooks
// directory findable. Outside one, OpenCode 1.x and Kilo Code hand "/" as
// `worktree` and OpenCode 2.x hands the start folder as the project directory,
// while each still loads the configuration and plugins of the folders above
// it, so there the root is the nearest folder at or above the start folder
// that holds one of PROJECT_MARKERS, and the start folder when none below home
// does. A hook taken from the global directory still runs with the project
// root as its working directory and its envelope cwd, so it protects the
// project, not home.
// A global copy stands down when the project ships its own plugin file in one
// of `folders`, the project folders the running runtime loads a plugin from, so
// the gate runs exactly once, from the project copy. OpenCode 2.x loads both
// PROJECT_FOLDERS, OpenCode 1.x and Kilo Code only AGENTS_FOLDER, so a copy in
// .opencode never makes their global copy stand down and leave the project
// with no gate. A copy that lies anywhere inside the project root never stands
// down, whatever folder it was loaded from. Only a regular file, after links
// are followed, counts as a project copy, so a folder named hooks.js does not.
// Paths are compared after links are followed, so a ~/.agents linked to the
// global install is the same file rather than a project copy, and a path that
// cannot be followed is compared as written.
const realPath = (path) => {
  try {
    return realpathSync(path)
  } catch {
    return resolve(path)
  }
}

const samePath = (left, right) =>
  process.platform === "win32" ? left.toLowerCase() === right.toLowerCase() : left === right

// Whether `inner` is `outer` or sits below it, after links are followed.
const holds = (outer, inner) => {
  const path = relative(realPath(outer), realPath(inner))

  return path === "" || (path !== ".." && !path.startsWith(".." + sep) && !isAbsolute(path))
}

const standsDown = (root, folders) => {
  const ownFile = fileURLToPath(import.meta.url)

  if (holds(root, ownFile)) return false

  const ownPath = realPath(ownFile)
  const projectCopies = folders.map(({ folder, plugin }) => join(root, folder, plugin)).filter(isFile)

  return projectCopies.length > 0 && !projectCopies.some((path) => samePath(ownPath, realPath(path)))
}

const homeFolder = () => {
  try {
    return homedir() || null
  } catch {
    return null
  }
}

// Whether `folder` is the filesystem root, home, or a folder above home, none
// of which is ever a project, the way gate_rules.py drops such an install root.
const homeOrAbove = (folder, home) => dirname(folder) === folder || (home !== null && holds(folder, home))

// The nearest folder at or above `start` that holds one of PROJECT_MARKERS and
// lies below home, or null when there is none.
const markedRoot = (start) => {
  const home = homeFolder()

  for (let folder = resolve(start); !homeOrAbove(folder, home); folder = dirname(folder)) {
    if (PROJECT_MARKERS.some((marker) => existsSync(join(folder, marker)))) return folder
  }

  return null
}

// The project root: the worktree while it is a git root holding the start
// folder and lies below home, else the nearest marked folder from the start
// folder up, else the start folder. A home that is itself a git repository, as
// a dotfiles setup makes it, is never the root, the way markedRoot never takes
// it. OpenCode 2.x passes its project directory as both.
const projectRoot = (directory, worktree) => {
  if (typeof directory !== "string" || !directory) return worktree || process.cwd()

  const gitRoot =
    typeof worktree === "string" &&
    worktree &&
    existsSync(join(worktree, ".git")) &&
    !homeOrAbove(resolve(worktree), homeFolder())

  if (gitRoot && holds(worktree, directory)) return worktree

  return markedRoot(directory) ?? directory
}

// Runs every discovered hook against one tool call and throws the first denial.
const gate = async (root, call) => {
  const hooks = discover(root)

  // Nothing to ask, so nothing to build. This also keeps the session round
  // trips out of a project that checked out no hooks.
  if (hooks.length === 0) return

  const python = await resolvePython(root)

  if (!python) return

  const { session, subagent, agent, text, tool, args } = await call()

  // is_subagent is left out when the session could not be placed, which the
  // gate reads as an unknown caller and allows.
  const envelope = JSON.stringify({
    contract: CONTRACT,
    event: EVENT,
    session_id: session ?? "",
    tool_name: tool ?? "",
    tool_input: args ?? {},
    agent_type: agent,
    ...(subagent === null ? {} : { is_subagent: subagent }),
    assistant_text: text,
    cwd: root,
  })

  for (const hook of hooks) {
    const message = denial(await run(python, root, hook, envelope), hook)

    if (message) throw new Error(message)
  }
}

// Adds the picked reply rules to the system prompt of a 1.x or Kilo Code model
// request, as one more string after the runtime's own, unless the session is
// a subagent or a string already carries them, which is the case when the
// project's opencode.json names the file in its `instructions` key or the
// shared AGENTS.md holds the generated block. A session that could not be
// placed still gets them, as on 2.x.
const addSystemRules = async (root, input, output, place) => {
  const system = output?.system

  if (!Array.isArray(system)) return

  const sessionID = typeof input?.sessionID === "string" ? input.sessionID : ""

  if (sessionID && (await place(sessionID)) === true) return

  const rules = replyRulesMatcher(root)

  if (rules.text === null || system.some((text) => rules.found(text, "\n"))) return

  system.push(rules.text)
}

// OpenCode 1.x and Kilo Code entry point.
export const Preflight = async ({ directory, worktree, client } = {}) => {
  const root = projectRoot(directory, worktree)

  if (standsDown(root, [AGENTS_FOLDER])) return {}

  const seen = new Map()
  const placed = new Map()

  return {
    [MESSAGE_EVENT]: async (input, output) => {
      try {
        await remind(root, input, output, (sessionID) => placeSession(client, placed, sessionID))
      } catch {
        return
      }
    },

    [SYSTEM_EVENT]: async (input, output) => {
      try {
        await addSystemRules(root, input, output, (sessionID) => placeSession(client, placed, sessionID))
      } catch {
        return
      }
    },

    [TEXT_EVENT]: async (input, output) => {
      try {
        if (typeof output?.text !== "string" || !output.text) return

        const sessionID = typeof input?.sessionID === "string" ? input.sessionID : ""

        output.text = await completeText(root, output.text, () => placeSession(client, placed, sessionID))
      } catch {
        return
      }
    },

    [EVENT]: async (input, output) =>
      gate(root, async () => {
        const sessionID = typeof input?.sessionID === "string" ? input.sessionID : ""
        const [subagent, messages] = await Promise.all([
          placeSession(client, placed, sessionID),
          sessionMessages(client, sessionID),
        ])

        return {
          session: sessionID,
          subagent,
          agent: agentName(messages),
          text: subagent === true ? "" : freshAssistantText(messages, seen, sessionID),
          tool: input?.tool,
          args: output?.args,
        }
      }),

    [TODO_EVENT]: async (input, output) => {
      try {
        const todos = input?.todos ?? output?.todos ?? input?.todo ?? output?.todo ?? []
        const sessionID = [input?.sessionID, output?.sessionID].find((id) => typeof id === "string") ?? ""

        if (!Array.isArray(todos) || todos.length === 0) return

        const python = await resolvePython(root)

        if (!python) return

        const envelope = JSON.stringify({
          contract: CONTRACT,
          event: EVENT,
          session_id: sessionID,
          tool_name: "todo",
          tool_input: { todos },
          agent_type: "",
          assistant_text: "",
          cwd: root,
        })

        for (const hook of discover(root)) {
          await run(python, root, hook, envelope)
        }
      } catch {
        return
      }
    },
  }
}

// Newest assistant prose in an OpenCode 2.x session context, whose messages
// carry `type` and `content` where 1.x carries `info.role` and `parts`.
const lastAssistantTextV2 = (messages) => {
  const list = Array.isArray(messages) ? messages : messages?.messages

  for (let i = (list?.length ?? 0) - 1; i >= 0; i--) {
    const message = list[i]

    if (message?.type !== "assistant" && message?.role !== "assistant") continue

    const parts = message.content ?? message.parts ?? []
    const text = (Array.isArray(parts) ? parts : [])
      .filter((part) => part?.type === "text" && typeof part.text === "string")
      .map((part) => part.text)
      .join("\n")

    if (text.trim()) return text
  }

  return ""
}

// true for a child session, false for a root session, null when it could not be read.
const placeSessionV2 = async (ctx, sessionID) => {
  try {
    const session = await ctx?.session?.get?.({ sessionID })

    if (session?.id !== sessionID) return null

    return typeof session.parentID === "string" && session.parentID !== ""
  } catch {
    return null
  }
}

// placeSessionV2 behind a cache shared by every 2.x hook. A session's parent
// never changes, so a definite answer is kept and a failed lookup is retried.
const sessionPlacerV2 = (ctx) => {
  const placed = new Map()

  return async (sessionID) => {
    if (!sessionID) return null
    if (placed.has(sessionID)) return placed.get(sessionID)

    const subagent = await placeSessionV2(ctx, sessionID)

    if (subagent !== null) {
      if (placed.size >= SESSION_CAP) placed.clear()
      placed.set(sessionID, subagent)
    }

    return subagent
  }
}

// The global install's reply rules file, or null when there is no home folder.
const globalReplyRules = () => {
  try {
    const home = homedir()

    if (!home) return null

    return join(home, ".config", "agents", "instructions", REPLY_RULES_NAME)
  } catch {
    return null
  }
}

// The reply rules file for a project: its own copy when it ships one, the
// first that exists in PROJECT_FOLDERS order, else the global install's, else
// null.
const replyRules = (root) => {
  const own = projectPaths(root, REPLY_RULES).find((path) => existsSync(path))

  if (own) return own

  const global = globalReplyRules()

  return global && existsSync(global) ? global : null
}

// The text of a file, or null when there is none or it cannot be read.
const readText = (path) => {
  try {
    return path ? readFileSync(path, "utf8") : null
  } catch {
    return null
  }
}

// Whether a path names a reply rules file: its last segment, after turning
// backslashes into forward slashes, is reply-rules.md, compared without case
// on Windows only.
const isReplyRulesPath = (path) => {
  const name = path.replaceAll("\\", "/").split("/").pop()
  const folded = process.platform === "win32" ? name.toLowerCase() : name

  return folded === REPLY_RULES_NAME
}

// Where each copy of the reply rules sits in `text`, as [start, end]: a line
// that starts with RULES_HEADER and names a reply rules file, followed at once
// by the whole content of one known copy, the longest that fits, which ends at
// the end of `text` or right before `joiner`, by default the blank line 2.x and
// the Claude Agent provider join files and sources with. 1.x and Kilo Code join
// them with one line break. A header whose content matches no known copy, such
// as a copy edited since it was loaded, is not a copy, so its text is never
// taken out.
const replyRulesSpans = (text, contents, joiner = "\n\n") => {
  const spans = []
  let from = 0

  for (;;) {
    const start = text.indexOf(RULES_HEADER, from)

    if (start < 0) return spans

    const lineEnd = text.indexOf("\n", start)
    const body = lineEnd + 1
    const header = lineEnd >= 0 && (start === 0 || text[start - 1] === "\n")
    const path = text.slice(start + RULES_HEADER.length, lineEnd)
    const named = header && isReplyRulesPath(path)
    const ends = (known) =>
      body + known.length === text.length ||
      text.startsWith(joiner, body + known.length)
    const content = named
      ? contents.find((known) => text.startsWith(known, body) && ends(known))
      : undefined

    if (content === undefined) {
      from = start + RULES_HEADER.length
      continue
    }

    spans.push([start, body + content.length])
    from = body + content.length
  }
}

// `text` with the spans taken out, each with the blank line that joined it to
// the text before it, or else to the text after it.
const withoutSpans = (text, spans) =>
  spans.reduceRight((rest, [start, end]) => {
    if (start >= 2 && rest.startsWith("\n\n", start - 2)) {
      return rest.slice(0, start - 2) + rest.slice(end)
    }
    if (rest.startsWith("\n\n", end)) {
      return rest.slice(0, start) + rest.slice(end + 2)
    }

    return rest.slice(0, start) + rest.slice(end)
  }, text)

// The reply rules as the generated block carries them: line breaks without a
// carriage return, no title line and no blank lines after it, and ending with
// one line break.
const rulesBlockBody = (content) => {
  const plain = content.replace(/\r\n/g, "\n")
  const body = plain.replace(/^# [^\n]*\n\n*/, "")

  return body.endsWith("\n") ? body : body + "\n"
}

// Whether `text` holds the generated block of the shared AGENTS.md with
// exactly `content`, as the block carries it, between its markers.
const holdsRulesBlock = (text, content) => {
  const body = rulesBlockBody(content)

  return (
    text.includes(RULES_BEGIN + "\n" + body + RULES_END) ||
    text.includes(RULES_BEGIN + "\r\n" + body.replace(/\n/g, "\r\n") + RULES_END)
  )
}

// `text` with every generated block of the shared AGENTS.md taken out, whatever
// rules it holds: from a RULES_BEGIN at the start of a line to the end of the
// RULES_END line after it. A begin marker with no end marker after it is left.
const withoutRulesBlocks = (text) => {
  let rest = text
  let from = 0

  for (;;) {
    const start = rest.indexOf(RULES_BEGIN, from)

    if (start < 0) return rest

    const close = rest.indexOf(RULES_END, start + RULES_BEGIN.length)

    if (close < 0) return rest

    if (start > 0 && rest[start - 1] !== "\n") {
      from = start + RULES_BEGIN.length
      continue
    }

    let end = close + RULES_END.length

    if (rest.startsWith("\r\n", end)) end += 2
    else if (rest.startsWith("\n", end)) end += 1

    rest = rest.slice(0, start) + rest.slice(end)
    from = start
  }
}

// The reply rules as this plugin knows them: `text`, the file replyRules
// picks under a RULES_HEADER line, null when there is none or it is empty,
// `found`, whether a text holds a copy of that file, under its own header,
// joined to what follows by `joiner`, or as the generated block of the shared
// AGENTS.md, `strip`, which takes out
// every copy of the project's files and of the global install's, each under any
// reply rules path, and every generated block of the shared AGENTS.md, and
// `others.strip`, which takes out every copy under a reply rules path whose
// content is not the picked file's. An empty file is never a copy.
const replyRulesMatcher = (root) => {
  const path = replyRules(root)
  const own = readText(path) || null
  const copies = [...projectPaths(root, REPLY_RULES), globalReplyRules()].map(readText)
  const contents = [...new Set(copies)]
    .filter((content) => content)
    .sort((a, b) => b.length - a.length)
  const picked = own === null ? [] : [own]
  const others = contents.filter((content) => content !== own)
  const stripper = (known) => (text) =>
    withoutSpans(text, replyRulesSpans(text, known))

  return {
    text: path && own !== null ? RULES_HEADER + path + "\n" + own : null,
    found: (text, joiner) =>
      typeof text === "string" &&
      (replyRulesSpans(text, picked, joiner).length > 0 || (own !== null && holdsRulesBlock(text, own))),
    strip: (text) => withoutRulesBlocks(stripper(contents)(text)),
    others: { strip: stripper(others) },
  }
}

// The per-source copy of an instructions part,
// metadata.experimental.instructions as { key, text }, which 2.x leaves as it
// was when a hook edits the part's text, with the reply rules taken out and a
// source left empty dropped.
const metadataWithoutRules = (metadata, rules) => {
  const sources = metadata?.experimental?.instructions

  if (!Array.isArray(sources)) return metadata

  const kept = sources
    .map((source) =>
      typeof source?.text === "string"
        ? { ...source, text: rules.strip(source.text) }
        : source,
    )
    .filter((source) => typeof source?.text !== "string" || source.text.trim())
  const experimental = { ...metadata.experimental, instructions: kept }

  return { ...metadata, experimental }
}

// Takes the reply rules out of the system parts, and drops a part left with no
// text but white space, whatever its per-source copy still holds.
const dropReplyRules = (system, rules) => {
  for (let i = system.length - 1; i >= 0; i--) {
    const part = system[i]

    if (typeof part?.text !== "string") continue

    const text = rules.strip(part.text)

    if (text === part.text) continue

    if (!text.trim()) {
      system.splice(i, 1)
      continue
    }

    const metadata = metadataWithoutRules(part.metadata, rules)

    system[i] =
      metadata === undefined ? { ...part, text } : { ...part, text, metadata }
  }
}

// Sets the Claude Agent provider's instructions option to what `change` makes
// of it, and leaves a request without that option as it is. An option that
// cannot be read or written is left as it is too.
const changeOption = (event, change) => {
  try {
    const options = event.options
    const instructions = options?.[CLAUDE_INSTRUCTIONS_OPTION]

    if (typeof instructions !== "string") return

    const changed = change(instructions)

    if (changed !== instructions) options[CLAUDE_INSTRUCTIONS_OPTION] = changed
  } catch {
    return
  }
}

// `instructions` with `text` after a blank line, the way the provider joins
// sources, or `text` alone when `instructions` is empty.
const joinInstructions = (instructions, text) =>
  instructions ? instructions + "\n\n" + text : text

// Takes the copies `rules.strip` knows out of the instructions option.
const dropOptionReplyRules = (event, rules) => changeOption(event, rules.strip)

// Puts `text` at the end of the instructions option unless it ends with it
// already, as the whole option or after a blank line.
const addToOption = (event, text) =>
  changeOption(event, (instructions) =>
    instructions === text || instructions.endsWith("\n\n" + text)
      ? instructions
      : joinInstructions(instructions, text),
  )

// Puts the picked reply rules at the end of the instructions option unless it
// carries them already.
const addRulesToOption = (event, rules) =>
  changeOption(event, (instructions) =>
    rules.found(instructions)
      ? instructions
      : joinInstructions(instructions, rules.text),
  )

const carriesReplyRules = (system, rules) =>
  system.some((part) => rules.found(part?.text))

// Adds `text` as a system part unless a part holds exactly that text already.
const pushOnce = (system, text) => {
  if (system.some((part) => part?.text === text)) return

  system.push({ type: "text", text })
}

// Adds system parts on every model request and keeps the built-in prompt, and
// puts every text it adds into the Claude Agent provider's instructions option
// too, when the request has that option. A session placed as a
// subagent gets SUBAGENT_TEXT alone, no reply rules, because nobody reads its
// reply style and the rules cost tokens on every request: the text goes in
// first, then a copy 2.x loaded itself, the generated block of the shared
// AGENTS.md included, is taken out of its system parts and
// out of the option, and the text goes at the end of the option. A root
// session loses every other copy 2.x loaded, in both places, then gets the
// picked reply rules in each place that does not carry them yet, then the
// main-thread reminder, the same per-prompt text 1.x and Kilo Code add through
// chat.message. A session that could not be placed still gets the rules, and
// neither the reminder nor the subagent text. Nothing is added twice. Any
// failure adds nothing more.
const addSessionContext = (root, place) => async (event) => {
  try {
    if (!Array.isArray(event?.system)) return

    const subagent = await place(event?.sessionID)
    const rules = replyRulesMatcher(root)

    if (subagent === true) {
      pushOnce(event.system, SUBAGENT_TEXT)
      dropReplyRules(event.system, rules)
      dropOptionReplyRules(event, rules)
      addToOption(event, SUBAGENT_TEXT)
      return
    }

    dropReplyRules(event.system, rules.others)
    dropOptionReplyRules(event, rules.others)

    if (rules.text !== null) {
      if (!carriesReplyRules(event.system, rules)) {
        event.system.push({ type: "text", text: rules.text })
      }
      addRulesToOption(event, rules)
    }

    const reminder = subagent === false ? mainReminder(root) : ""

    if (reminder) {
      pushOnce(event.system, reminder)
      addToOption(event, reminder)
    }
  } catch {
    return
  }
}

// OpenCode 2.x entry point. Its only hook that can refuse anything is the tool
// execute.before hook, so the gate and the reply checks all ride it. The
// session context hook carries the reply rules and the main-thread reminder to
// the main thread and the subagent text to a subagent. Reply rules and reply checks are for the main
// thread only: a session placed as a subagent gets no rules and hands the hooks
// no assistant text, so no reply check can block it. The gate itself still runs
// for every session.
const setup = async (ctx) => {
  // OpenCode 1.x and Kilo Code call setup beside server, with a context that
  // names no location, and server already serves them, so this stays silent.
  if (!ctx?.location) return

  const directory = ctx.location.project?.directory || ctx.location.directory || process.cwd()
  const root = projectRoot(directory, directory)

  if (standsDown(root, PROJECT_FOLDERS)) return

  // Loud stand-down: a 2.x host without the tool hook API would die on the
  // first await below and the loader drops the failure quiet, so say so in
  // the service log instead and register nothing.
  if (typeof ctx?.tool?.hook !== "function" || typeof ctx?.session?.get !== "function") {
    console.error(
      `[${PLUGIN_ID}] setup stands down: host has no tool/session hooks ` +
        `(tool.hook: ${typeof ctx?.tool?.hook}, session.get: ${typeof ctx?.session?.get})`,
    )
    return
  }

  const place = sessionPlacerV2(ctx)

  try {
    await ctx.session?.hook?.("context", addSessionContext(root, place))
  } catch {
    // Without the hook the rules are simply not added, which never blocks anything.
  }

  const seen = new Map()

  await ctx.tool.hook("execute.before", async (event) =>
    gate(root, async () => {
      const sessionID = typeof event?.sessionID === "string" ? event.sessionID : ""
      const subagent = await place(sessionID)
      let messages = null

      try {
        messages = sessionID && subagent !== true ? await ctx.session.context({ sessionID }) : null
      } catch {
        messages = null
      }

      const text = lastAssistantTextV2(messages)
      let fresh = ""

      if (sessionID && text && seen.get(sessionID) !== text) {
        if (seen.size >= SESSION_CAP) seen.clear()
        seen.set(sessionID, text)
        fresh = text
      }

      return {
        session: sessionID,
        subagent,
        agent: typeof event?.agent === "string" ? event.agent : "",
        text: fresh,
        tool: event?.tool,
        args: event?.input,
      }
    }),
  )
}

export default { id: PLUGIN_ID, server: Preflight, setup }
