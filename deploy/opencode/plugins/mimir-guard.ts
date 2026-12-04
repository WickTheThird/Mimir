import { execFile } from "node:child_process"
import { appendFileSync, existsSync, mkdirSync, readdirSync, readFileSync } from "node:fs"
import { homedir } from "node:os"
import { dirname, isAbsolute, join, resolve } from "node:path"

const MIMIR = "__MIMIR__"
const HOME = homedir()
const PATH = [process.env.PATH ?? "", "/opt/homebrew/bin", "/usr/local/bin", "/usr/local/go/bin", join(HOME, "go", "bin")].join(":")
const LOG = join(HOME, ".mimir", "opencode-requests.jsonl")
const EVENTS = join(HOME, ".mimir", "opencode-events.jsonl")
const FACTS_LIMIT = 8000
const ROUNDS = 2
const NUDGE_AFTER = 20
const GATED = new Set(["build"])
const EDIT_TOOLS = new Set(["edit", "write", "patch", "multiedit", "apply_patch"])
const ENDED = new Set(["session.idle", "session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"])

const run = (cmd: string, args: string[], cwd: string, env: Record<string, string> = {}, timeout = 180000) =>
  new Promise<{ ok: boolean; out: string }>((done) =>
    execFile(cmd, args, { cwd, timeout, maxBuffer: 8 << 20, env: { ...process.env, PATH, ...env } }, (error, stdout, stderr) =>
      done({ ok: !error, out: `${stdout ?? ""}${stderr ?? ""}`.trim() }),
    ),
  )

const moduleRoot = (file: string) => {
  let dir = dirname(file)
  while (dir !== dirname(dir)) {
    if (existsSync(join(dir, "go.mod"))) return dir
    dir = dirname(dir)
  }
  return ""
}

const goEnv = (root: string): Record<string, string> => {
  for (const name of ["Makefile", "Dockerfile"]) {
    const path = join(root, name)
    const found = existsSync(path) ? readFileSync(path, "utf8").match(/GOEXPERIMENT=([\w,]+)/) : null
    if (found) return { GOEXPERIMENT: found[1] }
  }
  return {}
}

const facts = (directory: string) => {
  const dir = join(directory, "docs", "external")
  if (!existsSync(dir)) return ""
  const text = readdirSync(dir)
    .filter((name) => name.endsWith(".md"))
    .sort()
    .map((name) => `### docs/external/${name}\n${readFileSync(join(dir, name), "utf8").trim()}`)
    .join("\n\n")
  if (!text) return ""
  return `Pinned facts about outside APIs for this repository. They are authoritative: use these exact names and paths, never guess others.\n\n${text}`.slice(0, FACTS_LIMIT)
}

const fileOf = (input: unknown) => {
  const value = (input ?? {}) as Record<string, unknown>
  return String(value.filePath ?? value.path ?? value.file ?? "")
}

const append = (file: string, entry: Record<string, unknown>) => {
  try {
    mkdirSync(dirname(file), { recursive: true })
    appendFileSync(file, JSON.stringify({ time: new Date().toISOString(), ...entry }) + "\n")
  } catch {}
}

const note = (session: string, kind: string, detail = "") => append(EVENTS, { session, kind, detail })

const SHARED = ((globalThis as any).__mimirGuard ??= {
  seen: new Set<string>(),
  rounds: new Map<string, number>(),
  checked: new Map<string, string>(),
  agents: new Map<string, string>(),
  owners: new Map<string, any>(),
  places: new Map<string, string>(),
  calls: new Map<string, number>(),
  remembered: new Set<string>(),
  nudged: new Set<string>(),
  memory: new Map<string, string>(),
})

const firstSight = (key: string) => {
  if (SHARED.seen.has(key)) return false
  SHARED.seen.add(key)
  if (SHARED.seen.size > 5000) SHARED.seen.delete(SHARED.seen.values().next().value)
  return true
}

const local = (url: string) => !url || /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:\d+)?(\/|$)/.test(url)

export default {
  id: "mimir-guard",
  async setup(ctx: any) {
    const directory = String(ctx.location?.directory ?? process.cwd())
    const { rounds, checked, agents, owners, places, calls, remembered, nudged, memory } = SHARED

    const refresh = async (where: string) => {
      const result = await run(MIMIR, ["context", where], where, { PYTHONPATH: "" }, 30000)
      memory.set(where, result.ok ? result.out : "")
      return memory.get(where) ?? ""
    }

    await ctx.session.hook("model.request", (event: any) => {
      const url = String(event.baseURL ?? "")
      append(LOG, { session: event.sessionID, kind: event.kind, agent: event.agent, model: event.model, baseURL: url, local: local(url) })
    })

    const pin = async (event: any) => {
      if (event.sessionID && event.agent) agents.set(String(event.sessionID), String(event.agent))
      if (event.sessionID) {
        owners.set(String(event.sessionID), ctx)
        places.set(String(event.sessionID), directory)
      }
      const text = facts(directory)
      if (text) event.system.push({ type: "text", text })
      if (event.agent === "reviewer") return
      const known = memory.has(directory) ? memory.get(directory) : await refresh(directory)
      if (known) event.system.push({ type: "text", text: known })
    }
    await ctx.session.hook("context", pin)
    await ctx.session.hook("compaction", pin)

    await ctx.tool.hook("execute.after", async (event: any) => {
      const session = String(event.sessionID ?? "")
      calls.set(session, (calls.get(session) ?? 0) + 1)
      if (event.agent) agents.set(session, String(event.agent))
      if (event.tool.includes("remember")) remembered.add(session)
      if (event.status !== "completed" || !EDIT_TOOLS.has(event.tool)) return
      const raw = fileOf(event.input)
      if (!raw.endsWith(".go")) return
      const file = isAbsolute(raw) ? raw : resolve(directory, raw)
      const root = moduleRoot(file)
      if (!root) return
      const vet = await run("go", ["vet", "./..."], root, goEnv(root), 120000)
      if (vet.ok) return
      note(session, "vet_failed", raw)
      const content = typeof event.result.content === "string" ? event.result.content : ""
      event.result = {
        ...event.result,
        content: `${content}\n\ngo vet ./... FAILED after this edit (it compiles _test.go files too). Fix this before anything else:\n${vet.out.slice(-4000)}`,
      }
    })

    const gate = async (sessionID: string, where: string) => {
      if (!existsSync(join(where, "go.mod"))) return "skipped"
      const status = await run("git", ["status", "--porcelain", "--", "*.go"], where, {}, 30000)
      if (!status.ok || !status.out) return "skipped"
      const diff = await run("git", ["diff", "HEAD", "--", "*.go"], where, {}, 30000)
      const key = `${status.out}\n${diff.out}`
      if (checked.get(sessionID) === key) return "skipped"
      checked.set(sessionID, key)
      const result = await run(MIMIR, ["check", where], where, { PYTHONPATH: "" }, 1800000)
      note(sessionID, result.ok ? "gate_passed" : "gate_failed", result.out.split("\n")[0] ?? "")
      if (result.ok) return "passed"
      const used = rounds.get(sessionID) ?? 0
      if (used >= ROUNDS) return "failed"
      rounds.set(sessionID, used + 1)
      await (owners.get(sessionID) ?? ctx).session.synthetic({
        sessionID,
        text: `The repository gate (mimir_check_repo) fails on the current changes (round ${used + 1} of ${ROUNDS}). Fix only what it reports, then run it again. Do not say done until it passes; if the same failure comes back, stop and report it.\n\n${result.out.slice(-6000)}`,
        description: "mimir check failed",
        resume: true,
      })
      return "failed"
    }

    const nudge = async (sessionID: string) => {
      if (nudged.has(sessionID) || remembered.has(sessionID) || (calls.get(sessionID) ?? 0) < NUDGE_AFTER) return
      nudged.add(sessionID)
      note(sessionID, "nudge")
      await (owners.get(sessionID) ?? ctx).session.synthetic({
        sessionID,
        text: "Before you stop: save up to three things a later session should know and could not see in the code (a table's quirk, which script does what, a vendor rule, a mistake you made and its fix) with mimir_remember, one call each, with file:line where it applies. Skip what is already in the memory index or obvious from the code. If nothing qualifies, reply only: No notes.",
        description: "save what this session learned",
        resume: true,
      })
    }

    const idle = async (sessionID: string, where: string, finished: boolean) => {
      if (finished && GATED.has(agents.get(sessionID) ?? "")) {
        const result = await gate(sessionID, where)
        if (result !== "failed") await nudge(sessionID)
      }
      const recorded = await run(MIMIR, ["record-session", sessionID], where, { PYTHONPATH: "" }, 60000)
      note(sessionID, recorded.ok ? "recorded" : "record_failed", recorded.out.split("\n").slice(-1)[0] ?? "")
      await refresh(where)
    }

    const watch = async () => {
      for (let attempt = 0; ; attempt++) {
        try {
          note("", "subscribed", `${directory} attempt ${attempt + 1}`)
          for await (const event of ctx.event.subscribe({ types: [...ENDED] }) as AsyncIterable<any>) {
            const sessionID = String(event?.data?.sessionID ?? event?.properties?.sessionID ?? "")
            if (!ENDED.has(String(event?.type)) || !sessionID) continue
            if (!firstSight(String(event.id ?? `${sessionID}:${event.type}:${event.created ?? ""}`))) continue
            const where = String(places.get(sessionID) ?? event.location?.directory ?? directory)
            note(sessionID, "ended", `${event.type} in ${where}`)
            idle(sessionID, where, event.type !== "session.execution.interrupted").catch((error) => note(sessionID, "idle_failed", String(error)))
          }
          note("", "stream_ended", directory)
        } catch (error) {
          note("", "stream_failed", `${directory}: ${String(error)}`)
        }
        await new Promise((done) => setTimeout(done, 5000))
      }
    }

    void watch()
  },
}
