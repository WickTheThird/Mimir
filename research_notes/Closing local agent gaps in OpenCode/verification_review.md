# Verification and review: skills, reviewer checklists and Go tooling that would have caught the Qwen3.6-27B misses

Scope reminder (the seven misses being targeted):
1. Tests did not compile (fake client missing a new interface method); agent never ran build/vet/test.
2. DB CHECK allowed `pending/approved/rejected`; handler wrote `submitted/pending_review/failed`.
3. Trusted a caller-supplied ID that should be looked up server-side (a typo burns 1 of 3 vendor attempts).
4. No upload limits (count, size, MIME sniffing).
5. Wrote the HTTP response before the DB save; stored failed vendor calls as submissions.
6. No "one pending per entity" rule (should be a partial unique index).
7. Dead code: unused structs, ignored errors, unused functions.

## Public skill collections with verification/review skills, what they say, size, OpenCode compatibility, and evidence on which skills help small models

### Takeaway
obra/superpowers is the de facto verification/review skill set (MIT, ~330k stars, 15 skills, native OpenCode plugin for V1 and V2); its `verification-before-completion` (580 words) is exactly the "run it, read the output, then claim" rule that miss 1 lacked. But benchmark evidence says skills alone add little on software engineering (+4.5pp in SkillsBench SWE domain; +1.2% average and 39/49 skills with zero gain in SWE-Skills-Bench), so skills should be the instruction layer on top of mechanically enforced checks, not the enforcement itself. Use 2-3 focused skills, not many or "comprehensive" ones.

### Cited Findings

**obra/superpowers (repo-level)**
- 15 skills: test-driven-development, systematic-debugging, verification-before-completion, diagnosing-superpowers, brainstorming, writing-plans, executing-plans, dispatching-parallel-agents, requesting-code-review, receiving-code-review, using-git-worktrees, finishing-a-development-branch (verifies tests before merge/PR options), subagent-driven-development (fresh subagent per task, two-stage review: spec compliance then code quality), writing-skills, using-superpowers. MIT license, ~330.5k stars, ~29.6k forks — [obra/superpowers](https://github.com/obra/superpowers)
- Measured sizes (downloaded from main, 2026-12-01): verification-before-completion 580 words / 120 lines; test-driven-development 1475 words / 330 lines; systematic-debugging 1454 words / 283 lines; requesting-code-review 425 words / 95 lines (+ `code-reviewer.md` reviewer prompt template 915 words); receiving-code-review 913 words / 205 lines — [superpowers skills dir](https://github.com/obra/superpowers/tree/main/skills)

**verification-before-completion (content)** — [SKILL.md](https://github.com/obra/superpowers/blob/main/skills/verification-before-completion/SKILL.md)
- Description (the trigger text): "Use when about to claim work is complete, fixed, or passing, before committing or creating PRs - requires running verification commands and confirming output before making any success claims; evidence before assertions always".
- Iron law: "NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE"; "If you haven't run the verification command in this message, you cannot claim it passes."
- Gate function: IDENTIFY the command that proves the claim -> RUN the full command fresh -> READ full output, exit code, count failures -> VERIFY output confirms claim -> only then claim, with evidence.
- Table of claims vs required evidence, directly relevant to miss 1: "Build succeeds | Build command: exit 0 | Linter passing, logs look good"; "Tests pass | Test command output: 0 failures | Previous run, 'should pass'"; "Requirements met | Line-by-line checklist | Tests passing"; "Agent completed | VCS diff shows changes | Agent reports 'success'".
- Red flags list: "should/probably/seems to", "Great!/Perfect!/Done!" before verification, trusting agent success reports. Rationalization table: "Linter passed | Linter != compiler".
- Regression test pattern: write -> run (pass) -> revert fix -> run (MUST FAIL) -> restore -> run (pass).

**test-driven-development** — [SKILL.md](https://github.com/obra/superpowers/blob/main/skills/test-driven-development/SKILL.md)
- Description: "Use when implementing any feature or bugfix, before writing implementation code". Iron law "NO PRODUCTION CODE WITHOUT A FAILING TEST FIRST"; red-green-refactor with explicit "Verify RED - Watch It Fail" and "Verify GREEN" steps; tells the agent to run the repo's test command (`npm test`, `cargo test`, ...) and report any red test by name.
- Relevance: the "verify RED" step forces the test file to compile and run before implementation, which would surface the missing fake-client method (miss 1) immediately.

**requesting-code-review + code-reviewer.md** — [SKILL.md](https://github.com/obra/superpowers/blob/main/skills/requesting-code-review/SKILL.md), [code-reviewer.md](https://github.com/obra/superpowers/blob/main/skills/requesting-code-review/code-reviewer.md)
- Dispatches a general-purpose subagent with crafted context (description, plan/requirements, BASE_SHA..HEAD_SHA, `git diff`), "never your session's history". Mandatory after each task, after a major feature, and before merge.
- Reviewer prompt checks: plan alignment; code quality (error handling, edge cases); architecture (security concerns); testing ("Tests verify real behavior, not mocks?", "Integration tests where they matter?", "All tests passing?"); production readiness ("Migration strategy if schema changed?").
- Notable clauses: "a reasonable person's expectation is a requirement, and a spec's silence is not permission" (covers misses 3-6 that a ticket would not spell out); a "Declined to judge" list so nothing is dropped silently; read-only review; output Critical / Important / Minor with file:line, verdict "Ready to merge? Yes | No | With fixes".
- Gap for this use: the checklist is generic. It has no item for side-effect ordering, DB constraint vs code enums, server-side lookup of IDs, upload limits, or uniqueness invariants. A Go/HTTP/Postgres-specific checklist must be added (see next section).

**OpenCode compatibility**
- Superpowers ships a native OpenCode plugin. V1: `{"plugin": ["superpowers@git+https://github.com/obra/superpowers.git"]}`; V2 (OpenCode 2.0.4+): `{"plugins": [...]}`; pin with `#v7.0.2` (V2 needs >= v6.4.1). The plugin registers the skills dir (V1 via `config.skills.paths`, V2 via `ctx.skill.transform()`) and injects a using-superpowers bootstrap into the controller session (V1 `experimental.chat.messages.transform`; V2 `ctx.session.hook()` on context/compaction/generate). Delegated child sessions do NOT get the bootstrap — [docs/README.opencode.md](https://github.com/obra/superpowers/blob/main/docs/README.opencode.md)
- Personal skills: `~/.config/opencode/skills/<name>/SKILL.md`; project skills: `.opencode/skills/`. V2 priority: project > personal > superpowers; on V1 1.18.31 bundled superpowers skills win name clashes, so use distinct names — [docs/README.opencode.md](https://github.com/obra/superpowers/blob/main/docs/README.opencode.md)
- Tool-name mapping matters for a local model: V2 renamed `task`->`subagent`, `bash`->`shell`, `apply_patch`->`patch`, and dropped the todo tool — [docs/README.opencode.md](https://github.com/obra/superpowers/blob/main/docs/README.opencode.md)

**anthropics/skills**
- Current skill list: academy-guide, algorithmic-art, brand-guidelines, canvas-design, claude-api, discernment-nudge, doc-coauthoring, docx, frontend-design, internal-comms, mcp-builder, pdf, pptx, skill-creator, slack-gif-creator, theme-factory, web-artifacts-builder, webapp-testing, xlsx. None is a backend verification or code-review skill; useful only as format reference (skill-creator) — [anthropics/skills](https://github.com/anthropics/skills/tree/main/skills)

**trailofbits/skills (security review)**
- 47 plugins including differential-review, insecure-defaults, sharp-edges, static-analysis, semgrep-rule-creator, spec-to-code-compliance, fp-check, post-patch-validation, mutation-testing, property-based-testing, entry-point-analyzer, second-opinion — [trailofbits/skills](https://github.com/trailofbits/skills/tree/main/plugins)
- differential-review: security-focused diff review "Prioritizes auth, crypto, value transfer, external calls", git-blame history to detect regressions, blast radius by counting callers, test-coverage gaps for modified code — [differential-review README](https://github.com/trailofbits/skills/tree/main/plugins/differential-review)
- Installation shown is Claude Code `/plugin install`; the SKILL.md files themselves are portable to `~/.claude/skills` (which OpenCode also reads, per the brief) — same source. Not verified to run cleanly under OpenCode.

**Community backend-review skills (aggregator listings, unverified)**
- Listings exist for a backend design audit skill (tufantunc: error handling, input validation, transactional boundaries, idempotency, rate limiting), Dify's backend-code-review, and a Go backend review skill (nikitabarskov) with an idempotent-consumer rule — [skillsdirectory: tufantunc backend](https://www.skillsdirectory.com/skills/tufantunc-backend), [claudemarketplaces: dify backend-code-review](https://claudemarketplaces.com/skills/langgenius/dify/backend-code-review), [skillsmp: nikitabarskov review-backend](https://skillsmp.com/creators/nikitabarskov/dotfiles/agents-skills-review-backend). These come from directory aggregators; contents and quality not verified.

**Evidence on which skills help (and how much)**
- SkillsBench (arXiv 2602.12670): curated Skills +16.2pp average across 7 model-harness configs (range +13.6 to +23.3pp); self-generated Skills -1.3pp (only Opus 4.6 improves, ~+1.4pp; Codex/GPT-5.2 -5.6pp) — [SkillsBench](https://arxiv.org/html/2602.12670v1)
- SkillsBench per domain: Software Engineering +4.5pp (34.4% -> 38.9%), the smallest of 11 domains; Healthcare +51.9pp, Manufacturing +41.9pp. Authors attribute this to how well the domain is represented in pretraining — [SkillsBench](https://arxiv.org/html/2602.12670v1)
- SkillsBench skill design: 1 skill +17.8pp, 2-3 skills +18.6pp, 4+ skills +5.9pp; "detailed" +18.8pp, "compact" +17.1pp, "standard" +10.1pp, "comprehensive" -2.9pp; 16 of 84 tasks got worse with skills — [SkillsBench](https://arxiv.org/html/2602.12670v1)
- SkillsBench model scale: Claude Haiku 4.5 11.0% -> 27.7% with skills (+16.7pp) vs Opus 4.5 without skills 22.0%; paper says skills "can partially compensate" for model capacity — [SkillsBench](https://arxiv.org/html/2602.12670v1). Note internal inconsistency: Figure 2 caption says +12.66pp vs 16.2pp in text; arXiv says 86 tasks/11 domains while the NeurIPS poster says 84 tasks — [SkillsBench](https://arxiv.org/html/2602.12670v1), [NeurIPS 2026 poster](https://neurips.cc/virtual/2026/poster/139353)
- SWE-Skills-Bench (arXiv 2603.15401): 49 public SWE skills, ~565 task instances on pinned GitHub repos; 39 of 49 skills give zero pass-rate improvement, average +1.2%; token overhead from savings up to +451% with unchanged pass rates — [SWE-Skills-Bench](https://arxiv.org/abs/2603.15401). A mirror cites a 98-skill version (92/98 no significant effect, 76.6% -> 76.9%); version discrepancy unresolved — [deeplearn.org mirror](https://deeplearn.org/arxiv/857677/swe-skills-bench:-do-agent-skills-actually-help-in-real-world-software-engineering)
- SoK on agentic skills cautions that the quantitative skill findings come mainly from one non-peer-reviewed benchmark — [SoK: Agentic Skills](https://arxiv.org/pdf/2602.20867)

### Inferences
- For a 27B local model on Go backend work, a skill that tells it "how to write Go" is unlikely to help (SWE domain is well covered in pretraining). What it lacks is a procedure it reliably follows: run these commands, read the output, fix, repeat. That is what verification-before-completion encodes, and it is short (580 words), which fits the "compact/detailed, 2-3 skills" sweet spot.
- Ship 2-3 skills max for this flow: (a) verification-before-completion adapted to Go (concrete commands in the gate table), (b) a Go-HTTP-Postgres reviewer checklist used by a separate reviewer agent, (c) optionally TDD. Do not install all 15 superpowers skills plus Trail of Bits into a local model's context; SkillsBench shows 4+ skills drop to +5.9pp and comprehensive skills go negative.
- Do not let the model write its own skills from the failure (self-generated = negative); write the checklist by hand from these seven misses.
- Because skills are advisory and the model skipped verification entirely, the gate must also exist outside the model (next sections).

### Gaps
- No public benchmark found that measures superpowers' verification-before-completion specifically, or skills on Qwen-class open models; SkillsBench and SWE-Skills-Bench evaluated proprietary models (Claude, Gemini, GPT/Codex).
- Did not verify Trail of Bits or community backend-review skills load and trigger under OpenCode with a local model.

## Code review checklists/prompts for backend API handlers usable as a reviewer-agent prompt

### Takeaway
No published checklist found that covers all seven misses in one place; the best basis is OWASP API Security Top 10 2023 (API1 BOLA, API4 resource consumption, API6 business flows, API10 unsafe consumption of third-party APIs) plus the superpowers reviewer template's structure, extended with Go/Postgres-specific items (side-effect ordering, state values vs CHECK constraints, partial unique indexes). The reviewer must be a separate agent with only the diff + requirements + schema, and each item should be phrased as a yes/no question with file:line evidence.

### Cited Findings
- OWASP API Top 10 2023: API1 Broken Object Level Authorization (endpoints that accept object IDs must check access to that object); API2 Broken Authentication; API3 Broken Object Property Level Authorization; API4 Unrestricted Resource Consumption (no limits on bandwidth, compute, storage, or paid third-party calls); API5 Broken Function Level Authorization; API6 Unrestricted Access to Sensitive Business Flows (no safeguards against excessive use of a business process); API7 SSRF; API8 Security Misconfiguration; API9 Improper Inventory Management; API10 Unsafe Consumption of APIs (trusting third-party API data too readily) — [OWASP API Security Top 10 2023](https://api-security.owasp.org/editions/2023/en/0x11-t10)
- Mapping to misses: miss 3 (caller-supplied ID trusted, burns paid vendor attempts) = API1 + API6 + API4 (paid third-party calls); miss 4 (upload count/size/MIME) = API4; miss 5 (failed vendor call stored as a submission) = API10 (vendor result trusted without checking) — [OWASP API Security Top 10 2023](https://api-security.owasp.org/editions/2023/en/0x11-t10)
- Superpowers reviewer template structure to reuse: crafted context only (description, requirements, BASE..HEAD diff), "spec's silence is not permission", "Declined to judge" list, Critical/Important/Minor with file:line, explicit verdict, read-only — [code-reviewer.md](https://github.com/obra/superpowers/blob/main/skills/requesting-code-review/code-reviewer.md)
- Postgres partial unique index is the documented way to enforce "at most one row with a given condition", e.g. `CREATE UNIQUE INDEX ... ON t (entity_id) WHERE status = 'pending'` (docs example "Setting up a Partial Unique Index") — [PostgreSQL: Partial Indexes](https://www.postgresql.org/docs/current/indexes-partial.html)
- Go stdlib primitives the checklist should name: `http.MaxBytesReader` (caps request body size), `Request.ParseMultipartForm(maxMemory)`, `http.DetectContentType` (sniffs MIME from up to the first 512 bytes, ignoring client-sent Content-Type) — [net/http](https://pkg.go.dev/net/http)
- Trail of Bits differential-review prioritises "auth, crypto, value transfer, external calls" and test-coverage gaps for modified code; usable as the security half of the reviewer — [differential-review](https://github.com/trailofbits/skills/tree/main/plugins/differential-review)

Draft reviewer checklist (synthesised from the above; each item maps to a miss):
- Build: does the diff change an interface? List every implementer, including fakes/mocks in `_test.go`; does each implement the new method? (miss 1)
- State values: for every string/enum written to a DB column, quote the column's CHECK/ENUM from the migration and confirm each written value is in it; are these values defined once (generated or a single const block)? (miss 2)
- Trust boundary: for every ID/amount/status/owner taken from the request, is it looked up and authorised server-side before any paid or irreversible call? Would a typo or another user's ID cause a side effect? (miss 3, OWASP API1/API6)
- Limits: request body size cap (MaxBytesReader), max file count, per-file size, MIME sniffed from bytes with an allowlist, rate/attempt limits on paid vendor calls. (miss 4, OWASP API4)
- Ordering and partial failure: list side effects in order (vendor call, DB write, response write). Is the response written only after the commit succeeds? On vendor failure, what row (if any) is stored and with what status? Is the handler safe to retry (idempotency key or unique constraint)? (miss 5, OWASP API10)
- Invariants: every "only one X per Y" or "at most N" rule from the ticket: is it enforced by a DB constraint (partial unique index), not only by a check-then-insert in Go? Is the constraint violation mapped to a 409? (miss 6)
- Dead code: any type, func, field or return value added but unused; any `_ =` or unchecked `err`. (miss 7; mostly delegated to linters)
- Tests: is there at least one test that runs against a real Postgres with the real migrations for each new write path? (misses 2, 6)

### Inferences
- Misses 3, 5 and partly 6 are design errors no linter flags; they need either the reviewer checklist or a test written to the requirement ("typo'd ID does not call vendor", "vendor 500 leaves no submission row", "second pending insert returns 409"). Phrasing checklist items as concrete questions a 27B model can answer with a file:line beats generic "security concerns?" items like those in the superpowers template.
- Running the reviewer as a separate OpenCode agent (fresh context, read-only permissions) follows superpowers' design and avoids the implementer rationalising its own diff.

### Gaps
- Found no published, empirically evaluated checklist specific to Go HTTP handlers covering ordering of side effects vs response or DB-constraint/enum drift; the checklist above is synthesised, not sourced as a whole.
- Did not find measurements of how often a local 27B reviewer agent catches these classes of bugs; would need to be measured in MIMIR's own eval harness.

## Go tooling that catches these mechanically, and which runs fast enough after every edit

### Takeaway
Misses 1 and 7 are fully mechanical: `go vet ./...` (or `go test -run '^$' ./...`) compiles `_test.go` files and would have failed on the fake client; `golangci-lint` with `unused`, `errcheck`, `ineffassign`, `unparam` plus `deadcode -test` catch the dead code and ignored errors. Miss 2 is caught by (a) a testcontainers-go Postgres test that applies the real migrations (CHECK violation at insert), and (b) structurally, by switching the column to a Postgres ENUM and generating Go constants with sqlc (`emit_enum_valid_method`). Miss 6 is caught only by adding the partial unique index plus a real-DB test. Everything runs locally; testcontainers needs a local Docker-compatible runtime (Docker Desktop, Colima, Podman); Testcontainers Cloud is an optional cloud service to avoid.

### Cited Findings

**Compiling tests (miss 1)**
- `go build` "ignores files that end in '_test.go'", so a green `go build ./...` says nothing about test compilation — [cmd/go docs (alldocs.go)](https://github.com/golang/go/blob/master/src/cmd/go/alldocs.go)
- `go test` runs a high-confidence subset of `go vet` on the package and its test files (atomic, bools, buildtag, directive, errorsas, ifaceassert, nilfunc, printf, slog, stdversion, stringintconv, tests) and does not run the binary if vet fails — [cmd/go docs (alldocs.go)](https://github.com/golang/go/blob/master/src/cmd/go/alldocs.go)
- superpowers' own rationalization table: "Linter passed | Linter != compiler"; "Build succeeds | Build command: exit 0" — [verification-before-completion](https://github.com/obra/superpowers/blob/main/skills/verification-before-completion/SKILL.md)

**golangci-lint (misses 7, partly 5)**
- Linter descriptions: errcheck (unchecked errors), govet, ineffassign (assignments never used), staticcheck, unused (unused constants, variables, functions, types), unparam (unused function params), bodyclose (HTTP response bodies closed), sqlclosecheck (`sql.Rows`, `sql.Stmt`, `pgx.Query` closed), rowserrcheck (`Rows.Err` checked), exhaustive (switch exhaustiveness on enum-like types), contextcheck, noctx, gosec (security), errorlint, wrapcheck, nilerr (returns nil after checking err != nil), musttag — [golangci-lint linters](https://golangci-lint.run/docs/linters/)
- v2 config: `linters.default` is one of `standard` (the default), `all`, `none`, `fast` (only linters marked fast; list with `golangci-lint help linters --json | jq '[ .[] | select(.fast==true) ] | map(.name)'`) — [.golangci.reference.yml](https://github.com/golangci/golangci-lint/blob/main/.golangci.reference.yml), [config file docs](https://golangci-lint.run/docs/configuration/file/)
- Diff-scoped runs for agent loops: `issues.new-from-rev: HEAD`, `new-from-merge-base: main`, `new-from-patch: <file>`, `whole-files: true` (report anywhere in changed files) — [config file docs](https://golangci-lint.run/docs/configuration/file/)
- From prior knowledge, not re-verified this session: the v2 `standard` set is errcheck, govet, ineffassign, staticcheck, unused (staticcheck absorbed gosimple/stylecheck in v2).

**deadcode (miss 7, whole-program)**
- `golang.org/x/tools/cmd/deadcode` (v0.53.0 on pkg.go.dev) reports functions unreachable from `main` via Rapid Type Analysis; `-test` includes test executables to cut false positives; `-whylive=fn` shows the shortest path that keeps a function alive; `-filter`, `-json`. Limitations: one GOOS/GOARCH/tags config, does not understand `//go:linkname`, dead methods may still be needed to satisfy an interface ("Some judgement is required") — [deadcode](https://pkg.go.dev/golang.org/x/tools/cmd/deadcode)
- Difference from `unused`: `unused` is per-package (unexported identifiers), deadcode is whole-program from `main` and can flag exported functions that nothing calls (inference from the two descriptions above; not stated on the deadcode page).

**Real Postgres tests (misses 2, 6)**
- testcontainers-go postgres module: `postgres.Run(ctx, "postgres:16-alpine", postgres.WithInitScripts(...), postgres.WithDatabase(...), postgres.BasicWaitStrategies())`; `WithOrderedInitScripts` for dependent migrations; no default wait strategy (set one); `ctr.ConnectionString(ctx, "sslmode=disable")` — [testcontainers-go postgres](https://golang.testcontainers.org/modules/postgres/)
- Snapshot/Restore: start with `postgres.WithSQLDriver("pgx")`, run migrations, `ctr.Snapshot(ctx)` once, `ctr.Restore(ctx)` in each test cleanup for a clean DB without recreating the container; do not name the DB `postgres` — [testcontainers-go postgres](https://golang.testcontainers.org/modules/postgres/)
- Requires a Docker-compatible runtime; the docs link separate setup pages for Colima, Podman, Rancher Desktop — [testcontainers-go postgres](https://golang.testcontainers.org/modules/postgres/)

**Keeping DB and Go values in sync (miss 2)**
- sqlc maps Postgres enums to a Go string type with constants, e.g. `type Status string; const (StatusOpen Status = "open"; StatusClosed Status = "closed")` — [sqlc datatypes](https://docs.sqlc.dev/en/latest/reference/datatypes.html)
- sqlc options `emit_enum_valid_method` ("generate a Valid method on enum types, indicating whether a string is a valid enum value") and `emit_all_enum_values` ("emit a function per enum type that returns all valid enum values") — [sqlc config reference](https://github.com/sqlc-dev/sqlc/blob/main/docs/reference/config.md)
- The sqlc docs do not say CHECK (`status IN (...)`) constraints become enums; only `CREATE TYPE ... AS ENUM` does — [sqlc datatypes](https://docs.sqlc.dev/en/latest/reference/datatypes.html)

**Evidence that edit-time checks help agents**
- SWE-agent (GPT-4 Turbo, SWE-bench Lite 300): edit command with a linter guardrail that rejects edits introducing syntax errors scored 18.0%; "edit w/o linting" 15.0% (-3.0pp). 51.7% of trajectories had 1+ failed edits, and recovery odds fall as failed edits accumulate — [SWE-agent, arXiv 2405.15793](https://arxiv.org/pdf/2405.15793)

### Inferences
- Speed tiers on a typical service (inference from how the tools work; time it in the repo): per edit, `gofmt -l` + `go vet ./<changed pkg>/...` (type-checks tests too, sub-second to a few seconds with a warm cache); per task end, `golangci-lint run --new-from-rev=HEAD` with the standard set plus unparam/bodyclose/sqlclosecheck/rowserrcheck/nilerr/exhaustive, then `go test ./...`, then `deadcode -test ./...`; testcontainers integration tests (container start is seconds, Snapshot/Restore keeps per-test cost low) at the end of the task, not after every edit.
- `exhaustive` only helps if statuses are a typed enum; combined with sqlc-generated enum types, a switch over submission status that misses a DB value becomes a lint error.
- The surest fix for miss 2 is structural: one source of truth (Postgres ENUM or a lookup table) and generated Go constants, plus one integration test inserting each status the handler can write. Unit tests with a fake repo cannot catch it.
- gopls runs the same analyzers (vet passes, unusedparams, etc.) live; useful if OpenCode's LSP integration feeds diagnostics back to the model, but not verified here.

### Gaps
- No published per-edit timing numbers found for these tools on a mid-sized repo; must be measured locally.
- Did not verify whether OpenCode's built-in LSP diagnostics (gopls) are returned to the model after each edit in the current version.
- Did not find a tool that checks Go string literals against Postgres CHECK constraints directly; sqlc covers only ENUM types.

## Making "run checks before done" mandatory rather than optional, and evidence that enforced verification raises success for weaker models

### Takeaway
Make the gate external: one `make check` (or `scripts/check.sh`) target that runs gofmt, vet, golangci-lint, go test, deadcode, and integration tests with a non-zero exit; call it from an OpenCode plugin (`tool.execute.after` on edits for fast checks, `event` with `session.idle` for the full gate) and from a git pre-commit hook, and have the verification skill name that single command. The best quantitative evidence is SWE-agent's linter guardrail (+3.0pp, 15.0 -> 18.0% on SWE-bench Lite), plus SkillsBench showing written procedures help less in SWE than elsewhere; together they argue for mechanical enforcement over instructions.

### Cited Findings
- OpenCode plugin events include `file.edited`, `session.created`, `session.compacted`, `session.error`, `session.idle`, `tool.execute.before`, `tool.execute.after`; plugins get Bun's `$` shell; documented examples run a command on `session.idle` via the generic `event` hook and block a tool by throwing in `tool.execute.before` (`throw new Error("Do not read .env files")`) — [OpenCode v1 plugin docs](https://opencode.ai/v1/docs/plugins.md)
- `tool.execute.after` receives `(input, output)` with tool name, session ID and call ID, and output title/text/metadata — [OpenCode plugin API (mintlify mirror)](https://www.mintlify.com/anomalyco/opencode/sdk/plugin-api), [hook patterns](https://tessl.io/registry/pantheon-ai/opencode-toolkit/0.2.0/files/build-plugins/references/hook-patterns.md)
- Pitfall: `session.idle` must be handled inside the generic `event` hook (`event.type === "session.idle"`); registering unsupported names as direct hook keys means they never fire — [caveman issue #418](https://github.com/JuliusBrussee/caveman/issues/418), [OpenCode docs](https://opencode.ai/docs/en/plugins/)
- OpenCode V2 (2.0.4+) uses a `plugins` key and a different plugin API (`setup()`, `ctx.session.hook()`); V1 hooks and V2 hooks differ, so a check plugin must target the installed version — [superpowers README.opencode.md](https://github.com/obra/superpowers/blob/main/docs/README.opencode.md), [OpenCode plugins (current docs)](https://opencode.ai/docs/plugins.md)
- SWE-agent linter guardrail ablation: 18.0% with vs 15.0% without (GPT-4 Turbo, SWE-bench Lite); "Linting is beneficial for stymieing cascading errors" — [SWE-agent](https://arxiv.org/pdf/2405.15793)
- superpowers' gate explicitly treats "agent reports success" as insufficient and requires VCS diff + command output — [verification-before-completion](https://github.com/obra/superpowers/blob/main/skills/verification-before-completion/SKILL.md)
- golangci-lint `new-from-rev`/`new-from-merge-base` let the gate fail only on issues the agent introduced, so pre-existing lint debt does not make the gate unusable — [golangci-lint config](https://golangci-lint.run/docs/configuration/file/)

Suggested gate shape (synthesised from the sources above):
```make
check-fast:   ## after every edit
	gofmt -l . | tee /dev/stderr | (! read)
	go vet ./...
check:        ## before claiming done; exit code is the verdict
	$(MAKE) check-fast
	golangci-lint run --new-from-rev=HEAD
	go test ./...
	deadcode -test ./...
	go test -tags=integration ./...   # testcontainers Postgres, real migrations
```
OpenCode plugin: on `tool.execute.after` for edit/write tools run `make check-fast` and append its output to the tool result; on `event` `session.idle` run `make check` and surface failures. Verification skill: "the only accepted evidence of done is `make check` exit 0 in this message, pasted".

### Inferences
- The observed failure (agent never ran build/vet/test) is precisely what an edit-time hook removes: the model cannot skip a check that runs after every edit and whose output lands in its context, in the same way SWE-agent's guardrail rejected bad edits.
- Appending check output to the edit tool's result (rather than only notifying the human on idle) is what turns the hook into feedback the model acts on; confirm the installed OpenCode version allows mutating `output` in `tool.execute.after`.
- For MIMIR's eval harness, the gate result (`make check` exit code + integration tests) doubles as a cheap, objective acceptance signal for best-of-N selection, consistent with the "eval harness is the selection mechanism" thesis.

### Gaps
- Not confirmed whether an OpenCode plugin can stop the session from ending or inject a new user turn on `session.idle` failure (re-prompt loop); docs show notifications and tool blocking only. The SDK client (`client.session.*`) may allow a follow-up prompt but this was not verified.
- Found no study measuring enforced verification specifically on Qwen-class or other open local models; the SWE-agent evidence is GPT-4 Turbo (2024).
- Did not find published per-tool latency for `go vet` / golangci-lint on a mid-sized repo to set an exact per-edit budget.
