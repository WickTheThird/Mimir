# OpenCode v2 extension surface for a local coding model (plugins, hooks, config, community packs)

Scope: what in OpenCode v2 (installed: `@opencode/cli` 2.0.29; npm latest on 2026-12-01 is 2.4.3) can fix three observed failures of Qwen3.6-27B (Ollama, 64K): (a) "done" without go build/vet/test, (b) a vendor doc page lost after 9 compactions, (c) frequent compaction at 64K.

Method note: much of this was verified by reading the installed binary's embedded JS bundle (strings extracted from `/opt/homebrew/lib/node_modules/@opencode/cli/node_modules/@opencode/cli-darwin-arm64/bin/opencode`, read-only) because the public docs track the latest 2.4.x and partly still show V1 pages. "Binary" below means that file at 2.0.29. Docs at opencode.ai describe the latest release, so a feature in the docs may be newer than 2.0.29.

Source shorthand:
- BIN = the 2.0.29 binary above (strings, read-only)
- V1SDK = `~/.config/opencode/node_modules/@opencode-ai/plugin` 1.17.11 type definitions (`dist/index.d.ts`), the V1 plugin SDK installed in the user's config dir
- USERCFG = `~/.config/opencode/opencode.json` (read-only)

---

## 1. Plugin API in v2: hooks, events, post-edit checks, and "block the session from ending"

### Takeaway
V2 replaced the V1 hooks object (`tool.execute.after`, `experimental.session.compacting`, `event`, ...) with `Plugin.define({ id, setup(ctx) })` from the new package `@opencode/plugin`. V1 plugin code does not run in V2 at all. The V2 equivalents exist and are enough to build a "run go build/vet after each Go edit and feed the error back" plugin (`ctx.tool.hook("execute.after")` can replace the tool result), plus a re-prompt-on-idle loop (`ctx.event.subscribe` for `session.idle` + `ctx.session.prompt`/`synthetic`). There is no documented hook that blocks a session from finishing the way a Claude Code Stop hook does.

### Cited Findings
- V1 plugins do not run in V2: "V1 plugin implementations do not run in V2. Moving a file or renaming its config entry is not enough." Code must be rewritten with `Plugin.define` and `setup(ctx)`; a package can export both a V2 `setup()` and a V1 `server()` during transition (needs OpenCode >= 1.18.29) - [OpenCode: Migrate V1 plugins](https://opencode.ai/docs/build/plugins/migrate-v1/)
- Confirmed in the binary: the V1 hook name strings `"tool.execute.after"`, `"tool.execute.before"`, `experimental.session.compacting`, `experimental.compaction.autocontinue`, `experimental.chat.system.transform`, `experimental.chat.messages.transform`, `chat.params` occur 0 times in the 2.0.29 bundle - BIN (grep counts)
- The V1 SDK (what V1 docs and most community plugins target) defines hooks `event`, `config`, `tool`, `chat.message`, `chat.params`, `chat.headers`, `permission.ask`, `command.execute.before`, `tool.execute.before`, `shell.env`, `tool.execute.after`, `experimental.chat.messages.transform`, `experimental.chat.system.transform`, `experimental.session.compacting` (`output.context: string[]` appended to compaction prompt, `output.prompt` replaces it), `experimental.compaction.autocontinue`, `experimental.text.complete`, `tool.definition` - V1SDK `dist/index.d.ts` lines 174-320
- V2 plugin package is `@opencode/plugin` (npm latest 2.4.3; 2.0.29 exists), entrypoints `@opencode/plugin` (Promise API), `@opencode/plugin/effect`, `@opencode/plugin/rpc`, `@opencode/plugin/tui`; declare `effect` ^4 as a peer dependency, do not bundle it - [@opencode/plugin@2.0.29 README](https://cdn.jsdelivr.net/npm/@opencode/plugin@2.0.29/README.md); version via `npm view @opencode/plugin` (2.4.3, modified 2026-12-01)
- V2 module shape: `export default Plugin.define({ id: "example", async setup(ctx) { ... } })`; plugins in `.opencode/plugins/` auto-load; others listed in `plugins` in `opencode.json(c)` - [OpenCode: Build a plugin](https://opencode.ai/docs/build/plugins/)
- V1 -> V2 mapping table (selected): `tool.execute.before/after` -> `ctx.tool.hook("execute.before"/"execute.after")`; `event` -> `ctx.event.subscribe()`; `chat.params` -> `ctx.session.hook("context")` (edit `event.options`); `experimental.chat.system.transform` -> `ctx.session.hook("context")` editing `event.system`; `experimental.chat.messages.transform` -> `context` hook editing `event.messages`; `experimental.session.compacting` -> `ctx.session.hook("compaction")`; `experimental.compaction.autocontinue` -> "No direct equivalent"; `shell.env` -> `ctx.shell.hook("create.before")`; `permission.ask` -> `ctx.permission.hook("evaluate")` - [Migrate V1 plugins](https://opencode.ai/docs/build/plugins/migrate-v1/)
- V2 session hooks in 2.0.29 type defs: `prompt`, `context` (request + agent id + tools map), `compaction` (context fields + optional `result`; setting `result` skips the model call), `generate`, `title`, `model.request`, `http.request`, `http.response`, `experimental.ws.*`, `retry`; session domain methods `create, get, remove, switchAgent, switchModel, prompt, generate, command, compact, synthetic, interrupt, update, move, wait, context` - [@opencode/plugin@2.0.29 dist/promise/session.d.ts](https://cdn.jsdelivr.net/npm/@opencode/plugin@2.0.29/dist/promise/session.d.ts)
- V2 tool hooks: `execute.before` (tool name and input mutable) and `execute.after` (discriminated on `status`: `completed` with `result`, `error` with `error`); `ctx.tool.transform` editor has `list/get/namespace/add/update/remove` - [@opencode/plugin@2.0.29 dist/promise/tool.d.ts](https://cdn.jsdelivr.net/npm/@opencode/plugin@2.0.29/dist/promise/tool.d.ts)
- "For completed results, you can assign `event.result`" in `execute.after`; `context` hook example: `event.system.push({ type: "text", text: "Keep the review focused on correctness." })`; compaction hook example: `event.result = { summary: await summarize(event.messages) }`; the docs have no example of running a command after an edit and do not describe any hook that blocks a session from completing - [OpenCode: Server plugins](https://opencode.ai/docs/build/plugins/server/)
- Built-in plugins in the binary use exactly these hooks: the Plan-mode plugin uses `e.tool.hook("execute.after", ...)` to rewrite an edit error message and `e.session.hook("context", ...)` to splice a synthetic user reminder into `messages` and persist it with `e.session.synthetic({sessionID, text, resume:false})`; hook usage counts in the bundle: `session.hook("context")` 10, `("compaction")` 9, `("generate")` 9, `tool.hook("execute.before")` 2, `("execute.after")` 1 - BIN
- Tool results in the binary carry `{ output, content, metadata }`; `content` is the text the model reads (edit tool returns `content: "Edited <file> (N replacement(s))"`) - BIN (`opencode.tool.edit` plugin)
- V2 event types present in the binary include `session.idle` (`{sessionID}`), `session.status` (idle/busy/retry), `file.edited` (`{file}`), `session.compacted`, `session.compaction.started/ended/failed`, `session.execution.started/succeeded/failed/interrupted`, `lsp.updated` - BIN
- Session HTTP API in the binary: `POST /api/session/:id/synthetic` body `{id, text, description, metadata, delivery, resume}`; `POST /api/session/:id/compact`; `POST /api/session/:id/interrupt` (with `resume`); inbox "steering" delivery ("Steering wakes session execution") - BIN (embedded client)
- The V1 docs (still served) list `tool.execute.after`, `session.idle`, `file.edited` and the `experimental.session.compacting` example; these pages are labelled V1 - [OpenCode V1 plugins docs](https://opencode.ai/docs/plugins/) (page now only covers config/management and links to `/build/plugins`)

### Inferences
- A V2 "go-check" plugin is feasible with documented APIs only: in `ctx.tool.hook("execute.after")`, when `event.tool` is `edit`/`write`/`patch`, `status === "completed"` and the path ends in `.go`, run `go build ./... && go vet ./...` (from the plugin process with Node/Bun `child_process`; the docs say no plugin shell API is defined) and set `event.result = { ...event.result, content: event.result.content + "\n\ngo build/vet failed:\n" + stderr }`. The model then sees compiler errors in the same turn as its edit, which directly targets failure (a). Untested sketch:
  ```ts
  import { Plugin } from "@opencode/plugin"
  import { execFile } from "node:child_process"
  const run = (cmd: string, args: string[], cwd: string) =>
    new Promise<{ ok: boolean; out: string }>((r) =>
      execFile(cmd, args, { cwd, timeout: 120000 }, (e, so, se) => r({ ok: !e, out: (so + se).slice(-4000) })))
  export default Plugin.define({
    id: "go-check",
    async setup(ctx) {
      await ctx.tool.hook("execute.after", async (event) => {
        if (event.status !== "completed") return
        if (!["edit", "write", "patch"].includes(event.tool)) return
        const p = String((event.input as any)?.path ?? (event.input as any)?.filePath ?? "")
        if (!p.endsWith(".go")) return
        const cwd = ctx.options.cwd ?? process.cwd()
        const b = await run("go", ["build", "./..."], cwd)
        const v = b.ok ? await run("go", ["vet", "./..."], cwd) : b
        if (!v.ok) event.result = { ...event.result, content: `${event.result.content}\n\nCHECK FAILED (go build/vet):\n${v.out}` }
      })
    },
  })
  ```
  Field names (`event.input.path`, `event.result.content`, working directory source) must be verified against `tool.d.ts`/`types.d.ts` of the exact installed version; `go vet ./...` on a large repo can take seconds per edit, so scope to the edited package (`go vet ./pkg/...`) or debounce.
- A "do not stop while red" loop: subscribe to `session.idle` with `ctx.event.subscribe({ types: ["session.idle"], signal })`, run `go build ./... && go vet ./... && go test ./...` for the touched packages, and on failure call `ctx.session.prompt` (or `synthetic` with `resume: true`) with the failure text, with a retry cap (2-3) to avoid infinite loops. This is a re-prompt, not a true block; the user's MIMIR "futility stop" rule (two identical failures -> stop) maps onto the cap.
- `ctx.session.hook("context")` pushing a constant system line ("Do not say done until go build, go vet and go test ran after the last edit and passed") is cheap and cache-friendly because the text is identical on each request; a dynamic line (e.g. current failing check) would invalidate the prompt-prefix cache from that point.
- Because V1 strings are absent from 2.0.29, any V1-style file in `~/.config/opencode/plugins/` (the user has one, a status-reporting plugin) is very likely inert under V2 unless it also exports a V2 `setup`.

### Gaps
- Exact mutability of `event.result` fields and the exact input field name for the edited path in 2.0.29 (`path` vs `filePath`) were not read from `types.d.ts`; verify before writing the plugin.
- No documented working-directory accessor for plugins was confirmed (`ctx.options` holds plugin options only per V1SDK `v2/options.d.ts`); the session's directory may need `ctx.session.get`.
- Whether `ctx.session.prompt` from an idle handler races with the TUI's own idle handling was not tested.
- `file.edited` event mapping for V2 subscribers is not shown in the migration guide (exists as an event type in BIN).

---

## 2. Built-in LSP diagnostics and formatters

### Takeaway
In the installed 2.0.29 build there is no evidence of an LSP client: the `lsp` config key is parsed, but the bundle contains no `gopls`, no `textDocument/didOpen`/`publishDiagnostics`, and the edit tool returns only "Edited <file> (N replacements)". So LSP diagnostics are not fed back to the model in 2.0.29; a post-edit check must come from a plugin (section 1) or an MCP tool. Built-in formatters do exist in V2 (gofmt for `.go`) and run after write/edit/patch when enabled.

### Cited Findings
- V2 config schema accepts `lsp: boolean | { [name]: { disabled: true } | { command: string[], extensions?, disabled?, env?, initialization? } }` (`Config.LSP.Server`) - BIN (`Config.Info` / `Config.LSP.Server` classes)
- No LSP runtime strings found in 2.0.29: `gopls` 0 hits, `textDocument/publishDiagnostics|textDocument/didOpen` 0 hits, `typescript-language-server` 0 hits - BIN
- Edit tool output in 2.0.29: `content: "Edited ${file} (${n} replacement(s))"`, `metadata: {files}`; no diagnostics appended - BIN (`opencode.tool.edit`)
- The current LSP docs page is labelled V1: about 35 built-in servers including gopls (`.go`, requires `go` command); LSP disabled by default; `{"lsp": true}` enables all built-ins; `{"lsp": {"typescript": {"disabled": true}}}`; the page does not say whether diagnostics go to the model after edits - [OpenCode V1 LSP docs](https://opencode.ai/docs/lsp/)
- V2 llms.txt index lists no LSP page - [opencode.ai llms.txt](https://opencode.ai/llms.txt)
- Formatters: `"formatter": true` enables available built-ins; "They run after the write, edit, or patch tools change files" - [OpenCode Config docs](https://opencode.ai/docs/config/); `Config.Formatter.Entry` = `{disabled, command[], environment, extensions[]}` - BIN
- Built-in formatter table in 2.0.29 includes `gofmt` for `.go` with args `["-w","$FILE"]`, plus prettier, uv format, rubocop, mix, etc. - BIN

### Inferences
- `"formatter": true` is worth enabling for Go (gofmt -w after each edit) but only fixes formatting, not compile errors; it does not report anything to the model.
- For type/compile feedback in 2.0.29, the realistic options are: (1) the `execute.after` plugin above, (2) an MCP tool the agent must call (the user's MIMIR `check_repo`), or (3) a gopls-backed MCP server. Option 1 is the only one that does not depend on the model choosing to call a tool, which is the failure observed.
- Re-check LSP when upgrading to 2.4.x; docs lag the code in both directions.

### Gaps
- Whether 2.4.3 restored an LSP client was not verified (only 2.0.29 was inspected).
- No source found on whether V1's LSP reported only the edited file or the package.

---

## 3. Compaction controls, pinning, and pruning

### Takeaway
V2 compaction config is `compaction: { auto, keep: { tokens }, buffer }` (V1 keys `tail_turns`, `prune`, `preserve_recent_tokens`, `reserved` are migrated or warned). Defaults in 2.0.29 code: `auto: true`, keep 15000 recent tokens. The summary is forced into a fixed Markdown template (Objective / Requirements / Decisions / Work State / Next Move / Relevant Files / Important Context) that tells the model to preserve exact URLs and identifiers, but not page contents, which explains how a vendor doc page body is lost while its URL may survive. Durable "pin" options exist: `instructions` files (re-sent every request), session instruction entries via an experimental API, the `compaction` and `context` plugin hooks, and a separate model for the hidden `compaction` agent.

### Cited Findings
- V2 schema: `Config.Compaction` = `{ auto: boolean, keep: { tokens: number }, buffer: number|percent }` - BIN; docs: `auto` enables automatic compaction (`false` "disables new automatic compaction without discarding installed checkpoints"); `keep.tokens` example 15000, "Local summaries keep this much recent context"; `buffer` example `"15%"`, "the share of the model's context window kept free before automatic compaction starts"; native compaction per provider/model via `settings.compaction.type` = `"native"` or `"summary"` (local summary is default) - [OpenCode Config docs](https://opencode.ai/docs/config/)
- Defaults in code: `initial: () => ({ auto: true, keep: 15000 })`; auto compaction is skipped unless context usage reaches the model limit minus `buffer`; on overflow, request size is reduced by factors `[0.7, 0.5, 0.35]` - BIN (`SessionCompaction.compact`)
- V1 compaction keys still parsed for migration: `compaction.tail_turns`, `compaction.prune`, `compaction.preserve_recent_tokens` (-> `keep.tokens`), `compaction.reserved` (-> `buffer`) - BIN (config normalizer `yO`)
- Compaction uses the hidden `compaction` agent's model if one is configured (`e.get(jp.make("compaction"))` then `ne?.model`), else the session model; the context limit used for chunking is that model's limit - BIN; hidden maintenance agents are `compaction`, `title`, `summary` - [OpenCode Agents docs (V2)](https://opencode.ai/docs/agents/)
- The compaction prompt template (verbatim headings): `## Objective`, `## Requirements`, `## Decisions`, `## Work State` (`### Completed/Active/Blocked`), `## Next Move`, `## Relevant Files` (at most 15), `## Important Context` ("facts the next agent cannot continue without and cannot easily find on its own"); rules include "Preserve exact file paths, symbols, commands, error strings, URLs, and identifiers" and "Prefer short references over detailed restatement"; if the model's output lacks the headings it is re-asked once ("The previous response did not fill in the required summary template...") and then fails with "Compaction summary did not match the required template" - BIN
- `tool_output: { max_lines, max_bytes }` truncation; docs examples `max_lines 2000`, `max_bytes 51200` - [OpenCode Config docs](https://opencode.ai/docs/config/); user currently sets `max_bytes 20000`, `max_lines 400` - USERCFG; truncated outputs keep a pointer `metadata.outputPath` to the full output on disk - BIN
- `instructions`: "additional instruction files, globs, or HTTP(S) URLs, loaded alongside discovered AGENTS.md files", e.g. `["CONTRIBUTING.md", "docs/guidelines/*.md"]` - [OpenCode Config docs](https://opencode.ai/docs/config/); global `~/.config/opencode/AGENTS.md` and project AGENTS.md files are watched and reloaded - BIN (`opencode.config.instruction`)
- `references`: named local directories or Git repositories "available as external context" - BIN schema description; docs show `path`+`description` or `repository`+`branch` - [OpenCode Config docs](https://opencode.ai/docs/config/)
- Session instruction entries (experimental API): `PUT /api/experimental/session/:sessionID/instructions/entries/:key` "Attach or replace one durable instruction entry. Changes announce as updates at the next step boundary."; list and remove endpoints also exist - BIN (embedded API descriptions)
- Plugin compaction hook: `ctx.session.hook("compaction")` can set `event.result = { summary }` to skip the model call; register `context`, `compaction`, `generate`, `title` separately if a change must apply to every request kind - [Server plugins](https://opencode.ai/docs/build/plugins/server/), [Migrate V1](https://opencode.ai/docs/build/plugins/migrate-v1/)
- Community pruning: Dynamic Context Pruning (DCP) replaces pruned content with placeholders before requests (history untouched); strategies: `compress` tool (range mode; experimental message mode), deduplication of repeated identical tool calls, purge of errored tool inputs after N turns; config `dcp.jsonc` with `protectedTools`, `compress.maxContextLimit` (default 100000), `minContextLimit` (default 50000), `turnProtection` (default off, 4 turns), `protectUserMessages`; install `opencode plugin add @tarquinen/opencode-dcp@latest`; README warns pruning invalidates cached prefixes; no measured savings figures published; development slowed in favour of "Sleev", described as a local proxy - [Opencode-DCP/opencode-dynamic-context-pruning](https://github.com/Opencode-DCP/opencode-dynamic-context-pruning)
- DCP 3.2.1 (2026-11-16) declares `peerDependencies: { "@opencode-ai/plugin": ">=1.18.29" }` and depends on `@opencode-ai/sdk ^1.4.3` (V1 SDK packages) - `npm view @tarquinen/opencode-dcp` (2026-12-01)

### Inferences
- For failure (b), the most reliable pin with no code: save the vendor page to a repo file (e.g. `docs/vendor/<api>.md`) and add it to `instructions` (project `opencode.json` or AGENTS.md reference). It is then part of every request's system context and cannot be compacted away. Cost: its tokens are paid on every turn and shrink the 64K working space, so keep it to the relevant excerpt. Prefix caching keeps the repeat cost low if the file does not change.
- Second option: an external process (e.g. MIMIR's MCP server or a script) calls `PUT /api/experimental/session/:id/instructions/entries/vendor-doc` with the excerpt; this is session-scoped and survives compaction by design ("durable"). Experimental, may change.
- Third option: a V2 plugin `compaction` hook that appends a pinned block to the summary (or a `context` hook that re-injects pinned text each request). The template already has an `## Important Context` section; adding an instruction like "copy verbatim any API field names, endpoints and status codes from vendor docs into Important Context" via the hook is lighter than a full custom summary.
- For (c), levers in order of expected effect: (1) lower `tool_output.max_bytes` further or keep it at 20000 (one 20 KB output is roughly 5K tokens, about 8% of 64K); (2) set `agents.compaction.model` to the 256K variant of the same model already defined in USERCFG (`ollama/qwen3.6-256k`) so compaction itself does not have to chunk, while the working session stays at 64K; (3) lower `compaction.keep.tokens` from the 15000 default (each compaction then frees more room, so compactions are less frequent, at the risk of losing recent detail); (4) an explicit `buffer` so compaction starts before Ollama truncates. These are inferences from the code paths above, not measured.
- DCP's dependency on the V1 plugin SDK, combined with the V2 rule that V1 implementations do not run, means DCP is unlikely to work on 2.0.29 unless its package also exports a V2 `setup`; its README mentions installing via the "OpenCode V2 CLI", which conflicts. Treat as unverified until `opencode plugin check` shows it loaded.
- DCP's own caveat (cache invalidation) matters more for a local model than for a hosted one: the user's recorded measurement is an 18x speedup from prefix caching, so any plugin that rewrites earlier messages can cost more in prefill time than it saves in tokens.

### Gaps
- Default value of `buffer` in 2.0.29 was not found (only the docs example `"15%"`).
- Whether `instructions` URLs are fetched once or per request, and whether they are subject to `tool_output` truncation, was not confirmed.
- No measured data found for DCP savings or for any compaction setting on a 64K local model.
- Whether `agents.compaction.model` is honoured for the hidden agent via config (vs only via plugin agent transform) is inferred from code, not tested.

---

## 4. Community plugin packs and configs

### Takeaway
The well-known packs (oh-my-opencode and its forks, DCP) were built on the V1 plugin SDK and target cloud frontier models; their V2 compatibility on 2.0.29 is unconfirmed and in some cases the projects have moved elsewhere. The useful ideas (todo-continuation enforcement, verification loops, background agents) are easy to reimplement as a small V2 plugin with the hooks in section 1.

### Cited Findings
- oh-my-opencode's `todo-continuation-enforcer` hook: when the assistant has incomplete TODO items and goes idle, it continues the session; disable via `disabled_hooks`; `/stop-continuation` stops all continuation mechanisms - [WebSearch summary of oh-my-opencode docs and forks](https://github.com/alvinunreal/oh-my-opencode-slim), [glukhov.org deep dive](https://glukhov.org/ai-devtools/opencode/oh-my-opencode-agents) (secondary source)
- One blog advises against local models with oh-my-opencode except for privacy; this is an opinion without data - [glukhov.org](https://glukhov.org/ai-devtools/opencode/oh-my-opencode-agents)
- The upstream repo `code-yeongyu/oh-my-openagent` dev README now describes "OmO", a fork of the `pi` agent (`omo-ai`, `~/.omo/omo.jsonc`), not an OpenCode plugin; its `/bug` command sends logs, config and transcript to the OmO team; install script downloads from `get.omo.dev` - [oh-my-openagent dev README](https://raw.githubusercontent.com/code-yeongyu/oh-my-openagent/dev/README.md)
- npm: `oh-my-opencode` 5.1.90 (2026-11-30); `oh-my-opencode-slim` 3.0.8 (2026-11-22) depends on `@opencode-ai/plugin` 1.18.32 and `@opencode-ai/sdk` 1.18.32 (V1 SDK) - `npm view` (2026-12-01)
- Original oh-my-claudecode-opencode port defaults its three tiers to GitHub Copilot Claude models (cloud) - [oh-my-claudecode-opencode README](https://cdn.jsdelivr.net/npm/oh-my-claudecode-opencode@0.7.2/README.md) (via search summary)
- DCP: see section 3 (V1 SDK peer dependency; Sleev is the active successor, a local proxy) - [DCP repo](https://github.com/Opencode-DCP/opencode-dynamic-context-pruning)

### Inferences
- For a slow local 27B model, multi-agent packs (orchestrator + several background specialists) multiply prefill cost; the user has measured that Ollama serves qwen3.6 one request at a time, so parallel background agents would serialize. A single targeted plugin (go-check + idle re-prompt + pinned context) fits better than a full pack.
- Any pack whose default agents point at cloud models (Copilot, Claude, GPT, Gemini) would send code off-machine unless every agent's `model` is overridden to `ollama/...`. Flag for review before install.

### Gaps
- Did not verify whether `oh-my-opencode` 5.1.90 ships a V2 `setup` export (its npm metadata lists no SDK dependency; it may bundle one).
- No reports found of oh-my-opencode or DCP behaviour with Ollama or with a 64K window.

---

## 5. Custom agents (reviewer), commands, permissions, codemode

### Takeaway
V2 agents live under `agents.<id>` (or `.opencode/agents/<id>.md`) with `system`, `description`, `mode`, `model`, `steps`, `permissions`, `hidden`, `disabled`, `color`, `request`. A read-only reviewer is a `mode: subagent` agent with `edit` and `shell` denied; it runs through the `subagent` tool in a background child session. Commands support `agent`, `model` and `subagent`. MCP servers have a per-server `codemode` switch.

### Cited Findings
- `Config.Agent` fields in 2.0.29: `model, request, system, description, mode (subagent|primary|all), hidden, color, steps, disabled, permissions` - BIN
- V2 Agents docs: configure under `agents.<id>`; `system` replaces V1 `prompt`; built-ins `build`, `plan`, `general` (subagent, cannot launch more subagents), `explore` (read only); hidden `compaction`, `title`, `summary`; subagents run via the `subagent` tool in child sessions, "always in the background", parent gets a report when the child goes idle; access via permission rule `{ "action": "subagent", "resource": "reviewer", "effect": "allow" }` - [OpenCode Agents docs](https://opencode.ai/docs/agents/)
- Reviewer example from the docs (`.opencode/agents/reviewer.md`):
  ```md
  ---
  description: Reviews changes for correctness and regressions
  mode: subagent
  permissions:
    - action: edit
      resource: "*"
      effect: deny
    - action: shell
      resource: "*"
      effect: deny
  ---
  ```
  invoked by asking the primary agent to "use the reviewer subagent" - [OpenCode Agents docs](https://opencode.ai/docs/agents/)
- The subagent tool description lists available subagents with their `description` (non-primary, non-hidden, not denied) - BIN
- `experimental.subagent_depth`: "Maximum subagent nesting depth. Defaults to 1." - BIN
- `Config.Command` = `{ template, description, agent, model, subagent, subtask (deprecated alias) }` - BIN
- Permissions are an ordered rule list `{ action, resource, effect }` (top-level `permissions` and per-agent) - BIN, USERCFG; `policies` (`provider.use`, `tool.use`, `integration.use`) control access to providers/tools/integrations - BIN
- MCP local and remote server config has `codemode: boolean` - "Expose this server's tools through Code Mode. Defaults to true." Also `cwd`, `environment`, `disabled`, `timeout`, `protocol` (`legacy` default, `auto`, `2026-07-28`) - BIN (`Mcp.LocalConfig`, `Mcp.RemoteConfig`)
- Built-in tools declare `options: { codemode: false }` (edit, glob) while OpenCode's own management tools are `codemode: true` and reached through `execute` (e.g. "consider using `execute` to call `tools.opencode.session_move`") - BIN

### Inferences
- A `verify` path that does not rely on the model's judgement: define `agents.reviewer` with `model: "ollama/qwen3.6-64k"`, edits denied, shell allowed only for `go build`, `go vet`, `go test` patterns (if `shell` resources accept command patterns; verify), and a command `commands.verify = { template: "...", agent: "reviewer", subagent: true }`. Combined with the idle re-prompt plugin, this approximates a Stop-hook gate.
- Setting `"codemode": false` on the MIMIR MCP server exposes its tools as direct tool calls instead of through the `execute` code tool. For a 27B local model, direct calls are likely more reliable than writing code that calls tools, but this is untested here.
- Because subagents always run in the background and Ollama serves one request at a time, a reviewer subagent will queue behind the parent; expect added latency rather than parallelism.

### Gaps
- Whether `shell` permission `resource` matches command patterns (e.g. `go test *`) in V2 was not verified.
- How `steps` interacts with the idle re-prompt loop (whether a re-prompt resets the step budget) is unknown.

---

## Local-only / cloud flags (applies across sections)

### Cited Findings
- The user's top-level default `model` points to a remote LiteLLM endpoint, while the local models are under the `ollama` provider - USERCFG
- Hidden `compaction`, `title`, `summary` agents exist and compaction uses the compaction agent's model if set, else the session model - BIN, [Agents docs](https://opencode.ai/docs/agents/)
- `share` (`manual|auto|disabled`), `enterprise.url` sharing service, `websearch` providers (exa, firecrawl, parallel, tavily, tinyfish are built-in plugins) and `warming` keep-alive requests are V2 config features - BIN

### Inferences
- To keep all code local when using Qwen via Ollama, set `agents.compaction.model`, `agents.title.model`, `agents.summary.model` (and any custom agents) explicitly to `ollama/...`; otherwise a hidden agent that falls back to the default model could send transcript content to the remote endpoint. Also set `"share": "disabled"` and keep websearch denied (already denied in USERCFG permissions).
- DCP's tokenizer dependency (`@anthropic-ai/tokenizer`) is a local library; no evidence DCP calls a network service. oh-my-opencode forks default to cloud models and OmO has a `/bug` upload path.

### Gaps
- Not verified which model the hidden `title`/`summary` agents use when unset (session model vs top-level `model` vs `small_model`).
