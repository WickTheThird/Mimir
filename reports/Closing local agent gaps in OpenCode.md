# Take verification and lookup away from the model

Every gap Qwen3.6-27B showed on MSG-3106 closes the same way: move the step the model skipped out of its judgement and into something OpenCode or the repo runs on its own. The Meta field names were never hard to find: Meta publishes an llms.txt index whose "Partner-led business verification" entry is a `.md` page containing `end_business_id` and `business_documents[]` verbatim, so a fixed rule ("start at llms.txt, fetch `.md` only") plus a repo file that pins the found fields would have prevented both the 23-minute search and the loss across 9 compactions. The uncompiled tests are a harness gap: OpenCode 2.0.29 has no LSP client and no post-edit check, but its V2 plugin API can run `go vet` after every Go edit and write the compiler error into the edit result the model reads, which the model cannot skip. The DB CHECK mismatch and the design misses need two things no prompt supplies: a real-Postgres test and a separate reviewer agent working from a yes/no checklist written for this exact class of handler. The wrong-repo map is a binding bug, fixed by defaulting every tool to the session directory. One finding outranks all of these: the top-level `model` in `~/.config/opencode/opencode.json` is `litellm/GLM-5.3` on a company LiteLLM endpoint, and no hidden agent (`title`, `summary`, `compaction`) is pinned to Ollama, so transcript text can leave the machine even when the session runs on Qwen. The ranked list at the end gives twelve changes, most of them OpenCode configuration or repo files rather than MIMIR code, with snippets marked untested where no one has run them.

## The Meta fields were one index lookup away, then compaction threw them out

The failure looked like missing knowledge but was a retrieval path problem. Meta's root index at `developers.facebook.com/llms.txt` links per-product indexes for WhatsApp guides, the WhatsApp API reference, Marketing API, Messenger, Instagram and more, and every entry is a `.md` URL ([Meta root llms.txt](https://developers.facebook.com/llms.txt)). The WhatsApp guides index runs to 405 lines and about 330 links; line 250 is the partner-led business verification page ([WhatsApp llms.txt](https://developers.facebook.com/documentation/business-messaging/whatsapp/llms.txt)). That 14 KB page holds the real request: `POST .../v27.0/<BUSINESS_PORTFOLIO_ID>/self_certify_whatsapp_business` with **`-F 'end_business_id=...'` and repeated `-F 'business_documents[]=@...'`**, plus the submissions query that reads `end_business_id` back ([Meta .md page](https://developers.facebook.com/documentation/business-messaging/whatsapp/solution-providers/partner-led-business-verification.md)). The 10 404s came from guessing the legacy `/docs/whatsapp/...` tree, while the live tree is `/documentation/business-messaging/whatsapp/...` and is discoverable only from an index. Two traps sit on the obvious alternatives: `whatsapp/llms-full.txt` returns HTTP 200 but is a 962 KB HTML app shell with zero mentions of `end_business_id`, and Meta's official OpenAPI repo carries only a v23.0 spec with no `self_certify` endpoint at all, while the docs are on v27.0 ([meta/openapi](https://github.com/meta/openapi)). One quirk matters for tooling: the `.md` responses are wrapped in an HTML `<pre>` with entities such as `&#039;`, so a raw fetch needs unescaping before a grep for field names works.

This is the textbook low-frequency API hallucination. CloudAPIBench measured GPT-4o producing valid invocations of rarely-seen APIs only **38.58%** of the time, rising to **47.94%** with documentation retrieval, while sub-optimal retrieval cut accuracy on familiar APIs by 39.02 points; selective retrieval triggered only for unfamiliar APIs gave +8.20 points overall ([arXiv 2407.09726](https://arxiv.org/abs/2407.09726)). WAPIIBench found no open-source model solved more than 40% of web API call tasks when calls were checked against the spec ([arXiv 2509.20172](https://arxiv.org/abs/2509.20172)). The lesson is to make doc retrieval deterministic and to gate it on "this external API is not already used in the repo", not to make the model search harder.

Three local routes deliver the page. The cheapest is an AGENTS.md rule plus a narrowly allowed fetch. The user's current config denies `webfetch` for every resource, so the rule only works if either a Meta-only allow is added or the fetch goes through a tool; the permission list is ordered and the existing `skill` deny-then-allow pair suggests later rules win, but the URL-pattern form for `webfetch` is untested. The second route is arabold/docs-mcp-server, an MIT "open-source alternative to Context7" at v3.5.0 (released 2026-11-22) that indexes sites into local SQLite, embeds through Ollama's OpenAI-compatible endpoint with `nomic-embed-text`, renders JS-heavy pages with Playwright, and offers a `fetch_url` tool that turns one page into Markdown without indexing ([docs-mcp-server](https://github.com/arabold/docs-mcp-server); [embedding guide](https://github.com/arabold/docs-mcp-server/blob/main/docs/guides/embedding-models.md)). Its telemetry to PostHog is **on by default** and must be disabled with `--no-telemetry` or `DOCS_MCP_TELEMETRY=false` ([telemetry doc](https://github.com/arabold/docs-mcp-server/blob/main/docs/infrastructure/telemetry.md)), and `--read-only` cuts its tool list to six read tools ([MCP clients guide](https://github.com/arabold/docs-mcp-server/blob/main/docs/guides/mcp-clients.md)). The third is MIMIR's existing `docs` tool, which already takes a `url` argument, so teaching it to walk the vendor llms.txt is a small change if the user decides to keep that responsibility in MIMIR.

Context7 deserves a precise verdict because it works. A live query on 2026-12-01 against its WhatsApp library (built from Meta's own llms.txt, 6,217 snippets, updated 2026-11-19) returned the correct `self_certify_whatsapp_business` curl block with both field names on the first try ([Context7 context API](https://context7.com/api/v2/context?libraryId=/llmstxt/developers_facebook_business-messaging_whatsapp_llms_txt&query=partner-led%20business%20verification)). But its backend is proprietary and hosted by Upstash; self-hosting is an enterprise on-premise deal ([upstash/context7](https://github.com/upstash/context7); [Context7 on-premise](https://context7.com/docs/enterprise/on-premise)). Every query leaves the Mac, and the query text is written by the model, so a 27B model can paste identifiers or code into it. Since Context7's own WhatsApp entry is just Meta's public llms.txt, the local route reaches the same content with no cloud traffic. Context7 fails the "everything local" rule; DeepWiki's MCP is likewise remote and covers GitHub repos, not vendor APIs ([DeepWiki MCP](https://docs.devin.ai/work-with-devin/deepwiki-mcp)).

Finding the page was half the failure; keeping it was the other. OpenCode's V2 compaction keeps **15,000 recent tokens** beside a summary by default ([OpenCode compaction](https://opencode.ai/docs/compaction.md)), and the 2.0.29 binary forces that summary into a fixed template (Objective, Requirements, Decisions, Work State, Next Move, Relevant Files, Important Context) whose rules say to "preserve exact file paths, symbols, commands, error strings, URLs, and identifiers" but to prefer "short references over detailed restatement" (local inspection of the installed binary under `/opt/homebrew/lib/node_modules/@opencode/cli`). That is exactly how a page body disappears while at best its URL survives. Anthropic and Manus both recommend writing found facts to files outside the context and re-reading them, with Manus calling this "restorable compression": drop the page, keep the URL or path ([Anthropic](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents); [Manus](https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus)); neither publishes a controlled measurement. In OpenCode the strongest pin is one the harness re-injects without the model deciding to: AGENTS.md files become the post-compaction baseline, and editing a global or upward-discovered AGENTS.md mid-session makes OpenCode send "an instruction update" before the next request ([OpenCode instructions](https://opencode.ai/docs/instructions.md)). A memory MCP server is weaker for a 27B model because it needs the model to call "recall" after compaction, the very step a weak model skips. The concrete pattern is a repo file `docs/external/meta-self-certify.md` with the source `.md` URL, method, path, Graph version, content type and exact field names, one AGENTS.md line declaring those files authoritative, and a test that intercepts the HTTP client (`httptest` in Go) and asserts the multipart field names before the client is written. The test then survives any number of compactions and fails loudly if `legal_documents` ever reappears. The `instructions` array is an alternative pin, but sources conflict on whether V2 resolves its entries, so test it with a sentinel file before relying on it.

## Go's build skips test files, and 2.0.29 never shows the model a compiler error

The "done with tests that did not compile" claim has a mechanical cause beyond model laziness: **`go build` ignores files ending in `_test.go`**, so a green build says nothing about a fake client missing a new interface method, while `go test` and `go vet` compile test files and `go test` refuses to run if its built-in vet subset fails ([cmd/go docs](https://github.com/golang/go/blob/master/src/cmd/go/alldocs.go)). The model ran neither. Nothing in OpenCode 2.0.29 would have told it. The config schema parses an `lsp` key, but the binary contains no `gopls`, no `textDocument/publishDiagnostics` and no `didOpen`, and the edit tool returns only "Edited <file> (N replacements)" (local binary inspection). The OpenCode LSP page that describes gopls diagnostics as agent feedback is a V1 page ([OpenCode LSP docs](https://opencode.ai/docs/lsp)), so `"lsp": true` should not be expected to help on 2.0.29. Built-in formatters do exist and run gofmt after write, edit and patch when `"formatter": true` is set ([OpenCode config](https://opencode.ai/docs/config/)), but they report nothing to the model.

The hook that fixes this exists in V2 under a new API. **V1 plugins do not run in V2 at all**: code must be rewritten with `Plugin.define({ id, setup(ctx) })` from `@opencode/plugin`, and the V1 hook names (`tool.execute.after`, `experimental.session.compacting`) occur zero times in the 2.0.29 bundle ([Migrate V1 plugins](https://opencode.ai/docs/build/plugins/migrate-v1/)). That also means the user's existing V1-style status plugin in `~/.config/opencode/plugins/` is very likely inert. The V2 replacement is `ctx.tool.hook("execute.after")`, which fires with `status: "completed"` and lets the plugin assign `event.result` ([OpenCode server plugins](https://opencode.ai/docs/build/plugins/server/); [tool.d.ts 2.0.29](https://cdn.jsdelivr.net/npm/@opencode/plugin@2.0.29/dist/promise/tool.d.ts)); OpenCode's own Plan-mode plugin uses this hook to rewrite edit results. A plugin that runs `go vet` on the edited package after every `.go` edit and appends failures to the result's `content` puts the compiler error into the same turn as the edit. A second piece subscribes to `session.idle` with `ctx.event.subscribe` and, on a failing `go test`, calls `ctx.session.prompt` or `synthetic` with `resume: true` ([session.d.ts 2.0.29](https://cdn.jsdelivr.net/npm/@opencode/plugin@2.0.29/dist/promise/session.d.ts)). That is a re-prompt, not a true block: no documented V2 hook stops a session from ending the way a Claude Code Stop hook does, so the loop needs a cap of two or three rounds, matching MIMIR's existing "same failure twice, stop" rule in `check_repo`.

The evidence that enforced checks beat instructions is modest but consistent. SWE-agent's linter guardrail on edits scored **18.0% against 15.0%** without it on SWE-bench Lite, and 51.7% of trajectories had at least one failed edit, with recovery odds falling as failures accumulated ([SWE-agent](https://arxiv.org/pdf/2405.15793)). Skills, by contrast, help software work least: in SkillsBench's first version curated skills added 16.2 points on average but only **4.5 points in software engineering**, the smallest of eleven domains; two or three skills added 18.6 points while four or more added 5.9, and "comprehensive" skills scored -2.9 ([SkillsBench](https://arxiv.org/html/2602.12670v1)). A later revision raised the SWE figure to +11.6 but kept the same ordering ([SkillsBench v4](https://arxiv.org/html/2602.12670v4)). SWE-Skills-Bench found 39 of 49 public SWE skills gave **zero improvement**, +1.2% on average, with token overhead up to +451% ([SWE-Skills-Bench](https://arxiv.org/abs/2603.15401)). The right skill is still worth having as the instruction layer over the mechanical gate. obra/superpowers' `verification-before-completion` is 580 words and states the rule the model broke: "NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE", with a table mapping "Build succeeds" to "Build command: exit 0" and the rationalisation "Linter != compiler" ([superpowers SKILL.md](https://github.com/obra/superpowers/blob/main/skills/verification-before-completion/SKILL.md)). Its content belongs inside the existing `mimir-verify` skill, naming one command. Installing the whole superpowers plugin is the wrong move here: it registers 15 skills and injects a bootstrap into every controller session ([superpowers OpenCode README](https://github.com/obra/superpowers/blob/main/docs/README.opencode.md)), which lands in the "4+ skills" band, and the user's permissions already deny non-`mimir-*` skills.

That single command should be a repo target, so the plugin, the skill, a pre-commit hook and MIMIR's `check_repo` all share one verdict. `golangci-lint` covers the dead-code miss with `unused`, `errcheck`, `ineffassign` and `unparam`, and `new-from-rev: HEAD` fails only on issues the agent introduced, so pre-existing lint debt does not make the gate unusable ([golangci-lint linters](https://golangci-lint.run/docs/linters/); [config](https://golangci-lint.run/docs/configuration/file/)). `deadcode -test` adds whole-program reachability from `main`, catching exported functions nothing calls, with the caveat that methods kept for interfaces need judgement ([deadcode](https://pkg.go.dev/golang.org/x/tools/cmd/deadcode)).

## A CHECK constraint mismatch only fails against real Postgres

The handler wrote `submitted`, `pending_review` and `failed` into a column whose CHECK allowed `pending`, `approved` and `rejected`. Unit tests with a fake repository cannot see this; the insert only fails in Postgres. testcontainers-go starts a real Postgres with the real migrations via `postgres.Run(ctx, "postgres:16-alpine", postgres.WithInitScripts(...), postgres.BasicWaitStrategies())`, and `Snapshot`/`Restore` give each test a clean database without restarting the container ([testcontainers-go postgres](https://golang.testcontainers.org/modules/postgres/)). It needs a local Docker-compatible runtime (Docker Desktop, Colima, Podman); Testcontainers Cloud is an optional cloud service to avoid. The structural fix removes the second copy of the truth: a Postgres `ENUM` instead of a CHECK, with sqlc generating Go constants plus a `Valid()` method via `emit_enum_valid_method` ([sqlc config](https://github.com/sqlc-dev/sqlc/blob/main/docs/reference/config.md)). sqlc does not turn `CHECK (status IN (...))` into an enum ([sqlc datatypes](https://docs.sqlc.dev/en/latest/reference/datatypes.html)), and no tool was found that checks Go string literals against CHECK constraints, so where the schema stays as-is, the minimum is one integration test that inserts every status the handler can write. The same real-DB test is the only thing that catches the missing "one pending per entity" rule once it exists as a partial unique index, `CREATE UNIQUE INDEX ... ON t (entity_id) WHERE status = 'pending'` ([PostgreSQL partial indexes](https://www.postgresql.org/docs/current/indexes-partial.html)), mapped to a 409. These tests are slow (container start is seconds), so they belong in the end-of-task gate, not the per-edit hook.

## Design misses need a reviewer with yes/no questions, not "check security"

Server-side lookup of the portfolio ID, upload limits, response-after-commit, not storing failed vendor calls and the one-pending rule are design errors no linter flags and no ticket spells out. Superpowers' reviewer template supplies a useful frame: crafted context only (requirements plus `BASE..HEAD` diff, never the session history), the clause "a spec's silence is not permission", a "Declined to judge" list, and Critical/Important/Minor findings with `file:line` ([code-reviewer.md](https://github.com/obra/superpowers/blob/main/skills/requesting-code-review/code-reviewer.md)). Its checklist is generic, though, and has no item for side-effect ordering, enum drift or uniqueness invariants. OWASP's API Security Top 10 maps the misses: trusting a caller-supplied ID that burns one of three paid vendor attempts is API1 plus API6 plus API4 (paid third-party calls); missing count, size and MIME limits is API4; storing a failed vendor call as a submission is API10, unsafe consumption of third-party APIs ([OWASP API Top 10 2023](https://api-security.owasp.org/editions/2023/en/0x11-t10)). Go's standard library names the fixes: `http.MaxBytesReader`, `Request.ParseMultipartForm(maxMemory)`, and `http.DetectContentType`, which sniffs the first 512 bytes and ignores the client's Content-Type ([net/http](https://pkg.go.dev/net/http)).

For a 27B model the checklist has to be phrased as concrete questions answerable with a file and line, because "security concerns?" invites a generic pass. No published checklist covers all seven misses; the one below is synthesised from the sources above and should be measured in MIMIR's eval harness before it is trusted. OpenCode V2 makes the reviewer first-class: a `mode: subagent` agent with `edit` and `shell` denied, invoked by the `subagent` tool in a fresh child session ([OpenCode agents](https://opencode.ai/docs/agents/)). Locally, it queues rather than runs in parallel: Ollama 0.32.5 serves qwen3.6 with one slot and ignores `OLLAMA_NUM_PARALLEL` (MIMIR commit `d1dbb75`), so the reviewer adds a sequential pass of a few minutes. That matches the earlier finding that a small, sequential clean-context reviewer is the one LLM-subagent pattern that pays on slow hardware, since the MAST failure study found an added verification step was the largest single fix at +15.6% ([MAST](https://arxiv.org/html/2503.13657v3)). Some of these misses are better turned into requirement tests than review items: "a typo'd portfolio ID does not call Meta", "a vendor 500 leaves no submission row", "a second pending insert returns 409".

## The mapping tool guessed because nothing bound it to the session's repo

MIMIR's `map_flow` and `plan_ticket` take an optional `repo`; when it is empty they pass only the question text downstream, so the repository is inferred from words in the question (`with_repo` in [src/mimir/mcp/agent.py](/Users/filipb/Documents/PERS/mimir/src/mimir/mcp/agent.py)). `code_change` already falls back to the working directory through `_resolve_repo`, which shows the fix is a few lines. OpenCode launches local MCP servers with a `cwd` resolved from the workspace and since v1.17.7 can send the workspace as an MCP root ([OpenCode v1.17.7 changelog](https://opencode.ai/changelog/v1.17.7.md)), but the MCP spec deprecated Roots in protocol 2026-07-28 and tells servers to take directories from tool parameters or server configuration instead ([MCP Roots](https://modelcontextprotocol.io/specification/2026-07-28/client/roots)). The robust pattern is the one Serena (`--project-from-cwd`) and gopls already follow: default every tool to the launch directory, resolve a named repo against the known list and reject unknown names with that list rather than fuzzy-guessing, and print the resolved path at the top of every result so a wrong binding is visible instead of looking like a right one.

For navigation inside the repo, OpenCode-side tools can cut the ~93 reads and ~74 greps without touching MIMIR. gopls ships an experimental MCP server (`gopls mcp`, since v0.20.0) with `go_workspace`, `go_search`, `go_file_context`, `go_package_api`, `go_symbol_references` and `go_diagnostics`; it does not send its model instructions at initialisation, so they must be generated with `gopls mcp -instructions` and loaded as standing instructions ([gopls MCP](https://go.dev/gopls/features/mcp); [instructions.md](https://raw.githubusercontent.com/golang/tools/master/gopls/internal/mcp/instructions.md)). Its `go_diagnostics` tool is also the closest thing to LSP feedback 2.0.29 can get, though only when the model calls it. It is scoped to one module unless a `go.work` spans several ([gopls workspace](https://tip.golang.org/gopls/workspace)). The only Go-specific numbers are from agent-lsp's own harness: **5x fewer bytes** than a modelled grep workflow on a 15K-line Go repo and **34x on Consul**, where a grep for `Close` returned 1,156 matches of which 12 were real references ([agent-lsp token savings](https://raw.githubusercontent.com/blackwell-systems/agent-lsp/main/docs/guide/token-savings.md)). The honest counterweight is one author-run benchmark where tuned grep beat a code-intelligence MCP on F1 (0.67 vs 0.58) while the MCP used 255 tokens and one call against 731 tokens and 11.8 calls ([DEV benchmark](https://dev.to/nike-17/i-benchmarked-code-retrieval-for-ai-coding-agents-on-60-tasks-f9h)). On a 64K window, fewer tokens and calls per answer is the win that matters, with grep kept for reference and dead-code questions. Serena covers the same ground plus polyglot repos and symbol-level edits, but adds a Python process and around 30 tool schemas, which the earlier tool-adherence measurement (80% at 4 tools, 33% at 18) argues against on this model.

## The default model is a company endpoint, and hidden agents can follow it

The installed config sets `"model": "litellm/GLM-5.3"`, served by the provider named "Telnyx LiteLLM" at `litellm-aiswe.query.prod.telnyx.io`, while Qwen lives under the `ollama` provider; the `agents` block sets only `steps` for `build` and `explore` and pins no model for `compaction`, `title` or `summary`, and there is no `share` key (local read of `~/.config/opencode/opencode.json`). OpenCode V2 runs those three hidden maintenance agents for every session ([OpenCode agents](https://opencode.ai/docs/agents/)). The 2.0.29 code uses the `compaction` agent's model if set, else the session model (local binary inspection), so compaction probably stayed on Qwen during MSG-3106; which model `title` and `summary` fall back to when unset was not verified, and the top-level `model` is the obvious candidate. Until proven otherwise, treat every session as possibly sending its first prompt, its summary text and repo snippets to the company endpoint. The fix costs four lines: set the top-level `model` to `ollama/qwen3.6-64k`, pin all three hidden agents to it, and set `"share": "disabled"`. Then confirm with a packet-level check (for example `lsof -i` or LiteLLM's own logs showing no requests) during one session, because the fallback rule is inferred from code.

The same lens rules out several popular add-ons. oh-my-opencode and its slim fork are built on the V1 plugin SDK (`oh-my-opencode-slim` 3.0.8 depends on `@opencode-ai/plugin` 1.18.32), the upstream now describes a separate agent whose `/bug` command uploads logs, config and transcript, and the original port defaults its tiers to Copilot-hosted Claude models ([oh-my-openagent README](https://raw.githubusercontent.com/code-yeongyu/oh-my-openagent/dev/README.md)). Dynamic Context Pruning also depends on the V1 SDK, so it is unlikely to load on 2.0.29, and its own README warns that pruning invalidates cached prefixes ([DCP](https://github.com/Opencode-DCP/opencode-dynamic-context-pruning)), which on this stack means trading an 18x cache speedup for token savings. Multi-agent packs would also serialise on Ollama's single slot.

## Twelve changes, ranked

The ranking puts the privacy precondition first, then changes that remove a decision from the model, then changes that inform the model. OpenCode and repo changes come before MIMIR changes, per the user's preference. "Untested" means nobody has run the snippet on 2.0.29; field names in plugin code in particular must be checked against the installed `@opencode/plugin` 2.0.29 type definitions. Note that npm's latest OpenCode is 2.4.3; upgrading may change LSP and plugin behaviour, so re-check items 2 and 11 after any upgrade.

| Rank | Change | Gap closed | Kind | Effort |
|---|---|---|---|---|
| 1 | Pin all models local, disable sharing | Local-only rule | OpenCode config | 10 min + one network check |
| 2 | V2 `go-check` plugin: vet after each Go edit, test on idle | 2, dead code | OpenCode plugin | Half a day |
| 3 | One `make check` gate in each Go repo | 2, 3, dead code | Repo | 1-2 hours per repo |
| 4 | Fold verification-before-completion into `mimir-verify` | 2 | Skill | 1 hour |
| 5 | llms.txt rule plus Meta-only fetch | 1 | AGENTS.md + permissions | 30 min |
| 6 | Pinned external-API facts file plus request-shape test | 1 | Repo + AGENTS.md | Per ticket, ~20 min |
| 7 | Read-only reviewer agent with the Go/HTTP/Postgres checklist | 4 | OpenCode agent | 2 hours |
| 8 | Real-Postgres tests; ENUM or one insert per status; partial unique index | 3, 4 | Repo | Half a day per service |
| 9 | gopls MCP per repo with its instructions | 5, reading volume | MCP server | 1 hour |
| 10 | Default MIMIR `map_flow`/`plan_ticket` to cwd, reject unknown repos, echo path | 5 | MIMIR | 1 hour |
| 11 | Compaction hook that copies pinned facts into the summary; `formatter: true` | 1 | OpenCode plugin + config | 2-3 hours |
| 12 | docs-mcp-server, local and read-only, for vendors without llms.txt | 1 | MCP server | 1 hour + indexing |

**1. Pin every model to Ollama (config documented, fallback behaviour untested).** Merge into `~/.config/opencode/opencode.json`, keeping the existing `build` and `explore` steps:

```json
{
  "model": "ollama/qwen3.6-64k",
  "share": "disabled",
  "agents": {
    "build": { "steps": 40 },
    "explore": { "steps": 8 },
    "compaction": { "model": "ollama/qwen3.6-64k" },
    "title": { "model": "ollama/qwen3.6-64k" },
    "summary": { "model": "ollama/qwen3.6-64k" }
  }
}
```

The notes suggest pointing `compaction` at `ollama/qwen3.6-256k` so summarising never has to chunk; on one Ollama slot that is a different model variant and likely forces a reload, so measure before switching. If the LiteLLM provider is still wanted for work, select it per session instead of as the default.

**2. A V2 post-edit check plugin (untested sketch from the notes).** Save as `~/.config/opencode/plugins/go-check.ts` (V2 auto-loads `.opencode/plugins/`; global placement may need a `plugins` entry). Verify `event.tool`, `event.input.path` versus `filePath`, the working-directory source, and that `event.result.content` is assignable in 2.0.29; scope `go vet` to the edited package on large repos.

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

Add, in the same plugin, a `ctx.event.subscribe({ types: ["session.idle"] })` handler that runs `make check` and on failure calls `ctx.session.synthetic` with `resume: true`, capped at two rounds per session (untested; whether a re-prompt from the idle handler races the TUI was not checked).

**3. One gate target (synthesised, untested in these repos).** The exit code is the verdict, and the plugin, the skill and `check_repo` should all call it:

```make
check-fast:   ## after every edit
	gofmt -l . | tee /dev/stderr | (! read)
	go vet ./...
check:        ## before claiming done
	$(MAKE) check-fast
	golangci-lint run --new-from-rev=HEAD
	go test ./...
	deadcode -test ./...
	go test -tags=integration ./...   # testcontainers Postgres, real migrations
```

Install with `brew install golangci-lint` and `go install golang.org/x/tools/cmd/deadcode@latest`; time `check-fast` on the real repo before wiring it per edit.

**4. Verification skill content.** Copy superpowers' gate function and claim/evidence table into `~/.config/opencode/skills/mimir-verify/SKILL.md`, replace its generic commands with `make check`, and add the line "`go build` does not compile `_test.go`; only `go vet` or `go test` proves tests compile." Keep the total under the existing four forced skills; do not install the superpowers plugin.

**5. Docs rule plus Meta-only fetch (permission pattern untested).** Add to `~/.config/opencode/AGENTS.md`: "For Meta APIs, start at https://developers.facebook.com/llms.txt, find the page there, and fetch only its `.md` URL. Never construct a docs URL. A 404 is not a source." Append after the existing `webfetch` deny:

```json
{ "action": "webfetch", "resource": "https://developers.facebook.com/*", "effect": "allow" }
```

**6. Pin found facts in the repo.** After the first successful fetch, the agent writes `docs/external/<vendor>-<endpoint>.md` (source URL, method, path, version, content type, exact field names copied from the curl block), and the project AGENTS.md says "Before writing code against an external API, read docs/external/*.md; field names there are authoritative." Then a `httptest` server test asserts the multipart field names before the client exists. Gate this on "API not yet used in this repo", per CloudAPIBench.

**7. Reviewer agent (shape from OpenCode docs, checklist synthesised, untested).** Save as `.opencode/agents/reviewer.md` or under `~/.config/opencode/agents/`:

```md
---
description: Reviews a Go diff against the ticket, read-only
mode: subagent
model: ollama/qwen3.6-64k
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: shell
    resource: "*"
    effect: deny
---
You get the ticket, the migrations and `git diff BASE..HEAD`. A spec's silence is not permission.
Answer each with yes/no and file:line:
1. Interface changed? Every implementer, including fakes in _test.go, has the new method?
2. Every status string written to a column: quote the CHECK/ENUM; is each value in it?
3. Every ID taken from the request: looked up and authorised server-side before any paid or irreversible call?
4. Body cap (MaxBytesReader), max file count, per-file size, MIME sniffed with DetectContentType against an allowlist?
5. Side effects in order: vendor call, DB commit, response. Response written only after commit? Failed vendor call stores what?
6. Every "only one X per Y" rule: enforced by a unique or partial unique index, mapped to 409?
7. Unused types, funcs, fields; ignored errors?
8. A real-Postgres test for each new write path?
Output Critical / Important / Minor, a "Declined to judge" list, and a verdict: ready / not ready.
```

**8. Real-DB tests.** Add a testcontainers-go Postgres suite with the real migrations and `Snapshot`/`Restore`, one insert per handler status, and a second-pending-returns-409 test; move statuses to a Postgres ENUM with sqlc `emit_enum_valid_method: true` where the schema can change. Needs Colima or Docker Desktop locally.

**9. gopls MCP (converted to the installed V2 `mcp.servers` shape, untested).** `go install golang.org/x/tools/gopls@latest`, then `gopls mcp -instructions > ~/.config/opencode/gopls-instructions.md` and reference it from AGENTS.md:

```json
{
  "mcp": {
    "servers": {
      "gopls": {
        "type": "local",
        "command": ["gopls", "mcp"],
        "codemode": false,
        "timeout": { "startup": 120000 }
      }
    }
  }
}
```

The notes' own snippet used the V1 `mcp.<name>` shape with `enabled`; 2.0.29 uses `mcp.servers.<name>` with `disabled`. Confirm the workspace binding by calling `go_workspace` from a sibling-repo session. `codemode: false` exposes tools as direct calls instead of through `execute`, which is plausibly easier for a 27B model but unmeasured.

**10. MIMIR repo binding.** In `map_flow_text` and `plan_ticket_impl`, resolve an empty `repo` through the same `_resolve_repo` path `code_change` uses, reject unknown names with the list of known repos, and start every result with "Repository: <path>".

**11. Compaction pin and formatter (hook documented, plugin untested).** A V2 `ctx.session.hook("compaction")` can append the contents of `docs/external/*.md` to the summary's Important Context, and `"formatter": true` turns on gofmt after edits. Leave `compaction.keep.tokens` at 15000 until compaction counts are logged; lowering it is an unmeasured trade.

**12. Local docs index for other vendors (snippet from the notes, untested end to end).** Use only for vendors without an llms.txt; index once from a terminal, then serve read-only:

```json
{
  "mcp": {
    "servers": {
      "docs": {
        "type": "local",
        "command": ["npx", "-y", "@arabold/docs-mcp-server@3.5.0", "--read-only", "--no-telemetry"],
        "environment": {
          "OPENAI_API_KEY": "ollama",
          "OPENAI_API_BASE": "http://localhost:11434/v1",
          "DOCS_MCP_EMBEDDING_MODEL": "nomic-embed-text:latest",
          "DOCS_MCP_TELEMETRY": "false"
        },
        "timeout": { "startup": 60000 }
      }
    }
  }
}
```

Indexing with `nomic-embed-text` will queue behind Qwen on the single Ollama slot, so run it outside agent sessions; whether `scrape` follows the `.md` links in an llms.txt start URL is unverified.

On the do-not-install list: Context7 and DeepWiki (cloud), the full superpowers plugin (15 skills and a bootstrap, past the point where skills stop helping), oh-my-opencode and DCP (V1 SDK, cloud defaults or cache-breaking), and Serena unless polyglot repos make gopls insufficient.

## Conclusion

The MSG-3106 run reads less like a model that is too small and more like a harness that asked a model to remember, choose and self-police at exactly the points where small models are weakest. Each failure had a deterministic counterpart that already existed: an index Meta publishes for agents, a compiler that rejects the broken fake, a database that rejects the wrong status, a working directory that names the repo. The 27B did not need to be smarter to use them, only to be unable to avoid them. That reframes the build-versus-extend question the user raised: OpenCode V2's plugin hooks and agent config are now strong enough to host most of the enforcement, and MIMIR's role narrows to what code computes better than a prompt (the fixed coding procedure, recall, repo binding), which is consistent with its thesis rather than a retreat from it.

The open risks are all measurable, and none has been measured yet. The plugin field names and idle re-prompt behaviour on 2.0.29, whether hidden agents ever fell back to the company endpoint, whether a reviewer with a yes/no checklist catches design misses on a 27B at a useful rate, and whether pinned fact files actually survive nine compactions should each get a replayed MSG-3106 run before and after, scored by `make check` exit code and the reviewer's findings, which turns this ticket into the benchmark the next round of changes is judged against.
