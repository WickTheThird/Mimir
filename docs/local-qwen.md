# Qwen3.6-27B as a local coding agent

A local model in an agent you already have: OpenCode or Codex CLI, served by
Ollama. Nothing here changes MIMIR. The point is a fair trial on a real
ticket before building anything else.

This machine: M4 Max, 128 GB, about 500 GB free, Ollama 0.32.5, OpenCode
2.0.29, Codex CLI 0.146.

## Why this model

Qwen3.6-27B's official card reports SWE-bench Verified 77.2 and
Terminal-Bench 2.0 59.3. Opus 4.5 reports 80.9 and 59.8; Opus 4.6 reports 65.4
on Terminal-Bench 2.0. These are vendor numbers, at full precision, in each
vendor's own agent harness. The 8-bit build below should lose little of
that, but nobody has measured it on your repositories yet.

## 1. Download (on power, about 30 GB)

Start Ollama first (open the app, or `brew services start ollama`). The
`client version` warning from `ollama --version` means the server is not
running.

```bash
ollama pull qwen3.6:27b-q8_0
```

The 4-bit default (`qwen3.6:27b`, 17 GB) is faster and a little worse.
Ollama also lists an MLX build, `qwen3.6:27b-coding-mxfp8` (31 GB), which may
be faster on Apple silicon; try it second.

## 2. Give it a real context window

Ollama's default context is far too small for an agent, and a small window
is the usual cause of broken tool calls. Make a 64K variant (the KV cache adds
about 4 GB):

```bash
printf 'FROM qwen3.6:27b-q8_0\nPARAMETER num_ctx 65536\n' > ~/.ollama/qwen36-64k.Modelfile
```

```bash
ollama create qwen3.6-64k -f ~/.ollama/qwen36-64k.Modelfile
```

Check it loads fully on the GPU with the right context:

```bash
ollama run qwen3.6-64k "reply with ok" && ollama ps
```

`ollama ps` should show `100% GPU` and a context of 65536.

Measured here on 2026-12-01 (q8_0, 64K): loads in 5.5 s, 32 GB resident,
generates about 15 tokens a second, reads a prompt at about 187 tokens a
second (a 640-line Python file, 9,757 tokens, took 52 s). Tool calls through
`/v1/chat/completions` come back as proper `tool_calls`. Reading is the cost
to watch: a cold 40K-token context is about 3.5 minutes. Ollama reuses the
shared start of the prompt between turns, so later turns mostly pay only for
what is new. If turns still feel slow, try the 4-bit `qwen3.6:27b` or the MLX
`qwen3.6:27b-coding-mxfp8` and compare.

## 3. OpenCode

Your `~/.config/opencode/opencode.json` already has the `litellm` provider.
Add an `ollama` entry next to it inside `"provider"`, and leave `"model"` as
it is so your default does not change:

```json
"ollama": {
  "npm": "@ai-sdk/openai-compatible",
  "name": "Ollama (local)",
  "options": { "baseURL": "http://localhost:11434/v1", "apiKey": "ollama" },
  "models": {
    "qwen3.6-64k": {
      "name": "Qwen3.6 27B Q8 64K",
      "limit": { "context": 65536, "output": 16384 }
    }
  }
}
```

In OpenCode, pick it with `/models`: **Qwen3.6 27B Q8 64K (local)**. Do not
pick `qwen3.6:27b-q8_0`, which OpenCode also finds by itself: it is the same
model on Ollama's small default context. OpenCode 2 has no `--model` flag on
the main command; for one-off prompts use
`opencode run -m ollama/qwen3.6-64k "..."`.

File writes work: on 2026-12-01 OpenCode 2.0.29 with this model created a
file in Build mode. The trivial task took 135 s, most of it reading
OpenCode's own system prompt and tool definitions on the first turn.

## 4. Codex CLI

`codex --oss -m qwen3.6-64k` does not work: `--oss` tries to download the
named model from Ollama's library, and `qwen3.6-64k` exists only on this
machine. Use OpenCode.

## 5. The trial

The question is whether a model on this machine alone can replace cloud AI,
so nothing here uses a hosted model except Claude Code as the bar to beat.
Use one real ticket you already finished, so you know the right answer.
Run it in the same repo two ways: Claude Code, then OpenCode (or Codex) with
Qwen3.6. Note for each:

- did it find the right files without you naming them
- did the edits apply, and did the tests pass
- how many times you had to correct it
- how long a turn takes once the context is large (prefill on a Mac is the
  slow part, not generation)

If Qwen3.6 falls short, the next local candidate is DeepSeek V4 Flash at
2 bits (92 to 96 GB, so close the other models first): a much larger model,
compressed harder, run by antirez's ds4 engine or an MLX build. Community
numbers put it at 20 to 34 tokens a second on a 128 GB MacBook.

If Qwen3.6 is close enough, MIMIR's useful pieces (the command safety check,
read-only kubectl, pasted error to source line, the map) can go in as MCP
tools inside that agent instead of MIMIR being its own front end.

## MIMIR inside OpenCode

`mimir mcp --profile agent` serves seven tools for a coding agent, each
answering in short markdown with the reading done by code:

| tool | what it does | time |
|---|---|---|
| `recall` | your Claude memory notes and every Claude Code and Codex session (subagents, archived and compressed ones too), read through digests in `~/.mimir/recall` | about 3 s |
| `docs` | outside docs from real pages, official sites first, failed pages said | about 5 s |
| `plan_ticket` | the ticket checked against the code, steps per file, nothing changed | minutes |
| `map_flow` | how a feature works, every fact at file:line | 1 to 2 min |
| `locate_error` | the lines that raise a pasted error, in every repo here | about 16 s |
| `check_repo` | the repo's own linters and tests, failures only | the suite's time |
| `cluster` | live cluster questions, read-only | varies |

Installed in `~/.config/opencode/opencode.json` under `mcp.servers.mimir`,
with a 20-minute execution timeout, and `~/.config/opencode/AGENTS.md` says
when to use each tool.

Measured 2026-12-01: OpenCode's own starting prompt with these tools is about
26,000 tokens. Ollama keeps one saved context, so two OpenCode sessions at
once evict each other and each turn re-reads up to 26K tokens (2 to 3
minutes). Run one session at a time.

## Changes from the agent research (2026-12-01)

From `reports/Making coding agents perform better.md`, the eleven ranked changes:

| # | change | state |
|---|---|---|
| 1 | tool-call parsing | measured: `mimir tool-probe` gave 20/20 well-formed calls (no leaks, valid arguments), first turn and after a tool result; Ollama uses its `qwen3.5` renderer and parser, not the broken Hermes mapping. 17/20 chose the intended tool: it picks `grep` over `locate_error` and `recall` |
| 2 | prompt cache | `mimir cache-report` reads Ollama's log: the live session reused 96-100% of a 45-49K prompt (1-24 s a turn). Ollama serves this model one request at a time ("architecture does not currently support parallel requests" for qwen35), so OLLAMA_NUM_PARALLEL has no effect and a bench run queues behind OpenCode. `num_ctx` is pinned at 65536 in the Modelfile and in OpenCode. Longer keep-alive: `launchctl setenv OLLAMA_KEEP_ALIVE 2h` then `brew services restart ollama` |
| 3 | smaller starting prompt | `mimir opencode-setup`: 16 unrelated skills, the web tools and 6 of OpenCode's 8 self-management tools hidden by permission rules; the first request went from 34,795 to 18,358 characters |
| 4 | fixed procedure in front | `code_change` tool: MIMIR's tested procedure in its own worktree, diff and apply command back; blocked hands back to OpenCode instead of a second free loop |
| 5 | stop conditions | `check_repo` says Stop after the same failure twice; the build agent is capped at 40 steps, explore at 8 |
| 6 | 35B-A3B trial | measured 2026-12-01 with `deploy/opencode/trial-35b.sh`, one run each, see below; the 35B is now the default |
| 7 | compact skills, forced | four skills under 1.2K characters each (`mimir-ticket`, `mimir-fix`, `mimir-verify`, `mimir-live`), anti-patterns first; the commands `/ticket`, `/fix`, `/verify`, `/live` put a skill's text into the prompt so the model does not have to choose it |
| 8 | bounded outputs | MIMIR's tools say "characters 1 to N of M" when they cut; OpenCode's own tool output capped at 20,000 bytes and 400 lines |
| 9 | subagent policy | `general` subagents denied; `explore` kept, at most 8 steps; exploration goes to MIMIR's tools |
| 10 | reviewer | `check_repo` with the ticket text: after the checks pass, a fresh-context review of the diff against the ticket, its verdict (complete, missing part, regression risk) a closed choice for Kev |
| 11 | best-of-N | `mimir overnight "<change>" --repo . --attempts 3`: whole attempts in separate worktrees, kept only if the procedure finished, the checks pass and every name the request asks for is in the diff; Kev breaks ties, never the smallest diff |

Not measured yet: whether the new skills and commands raise results (needs paired
runs with and without, plus a same-length control).
`mimir opencode-setup` is safe to run again; it backs up the config each time.

## 27B against 35B-A3B (2026-12-01)

`mimir bench --mode procedure`, one run per model, results in
`~/.mimir/bench/trial-20261201-1919/`:

| corpus | qwen3.6-64k (27B Q8) | qwen3.6-35b-64k (35B-A3B) |
|---|---|---|
| main (20) | 19, pairs 0.9, 7,304 s | 19, pairs 0.9, 1,197 s |
| heldout1 (10) | 8, pairs 0.8, 3,324 s | 10, pairs 1.0, 843 s |
| heldout2 (10) | 8, pairs 0.6, 4,536 s | 7, pairs 0.6, 819 s |
| total (40) | 35, 4.2 h | 36, 48 min |

The 35B is as good on this corpus and 5.3 times faster. Both fail
`h2-feature-alerts-sorted` (they wrongly decide the code already sorts) and
`h2-feature-csv-header`, so those two are hard cases, not model differences.
One run each: a one-task gap is within noise; three replicates are needed
before calling a small difference. Both held-out sets were used for tuning
earlier, so they compare models fairly but are not clean held-out scores.

## Closing the MSG-3106 gaps (2026-12-02)

From `reports/Closing local agent gaps in OpenCode.md`. `mimir opencode-setup` installs all of it:

| gap | change |
|---|---|
| company endpoint as default | top-level model and the hidden `compaction`, `title` and `summary` agents pinned to `ollama/qwen3.6-35b-64k`; `share: disabled`. The guard plugin logs every model request (kind, model, base URL, local or not) to `~/.mimir/opencode-requests.jsonl` |
| tests that never compiled | plugin `mimir-guard`: `go vet ./...` after every Go edit, failures appended to the edit result. `go build` skips `_test.go`; vet does not |
| done without running checks | on `session.idle` with changed Go files the plugin runs `mimir check`; a failure becomes a synthetic message that resumes the session, at most twice |
| one gate | `mimir check` (and `check_repo`): the repo's `make check` if it has one, else vet with the repo's `GOEXPERIMENT`, golangci-lint on new code only (the repo's own config, else `deploy/go/golangci.yml`: the standard set plus unparam, with the usual `Close` and `Encode` error checks excluded), staticcheck and `deadcode -test`, both failing only on the changed files, and the tests (database tests with `-count=1`, since migrations are not Go inputs and a cached pass could hide them). A `docker-compose.test.yml` Postgres with `migrations/` is started on a free port, migrated and torn down. On messaging-whatsapp: 96 s, all pass. A step that could not run says "did not run" and the gate is not a pass |
| wrong vendor field names | Meta's `llms.txt` rule in AGENTS.md and a Meta-only `webfetch` allow; found facts go in the repo's `docs/external/*.md`, which the plugin adds to every request and to compaction |
| design misses | `reviewer` subagent, read-only (edit denied, shell only for `git diff`, `status`, `show`, `log`), nine yes/no questions with file:line |
| wrong repo | `map_flow` and `plan_ticket` use the session's repo when none is named, refuse unknown names with the list, and start with `Repository: <path>` |
| reading volume | `gopls mcp` server; `formatter: true` |
| vendors without llms.txt | docs-mcp-server configured, local, read-only, telemetry off, but disabled until something is indexed |

## Getting better with use (2026-12-02)

The model never learns. What builds up is what it reads, and what we fix after reading its sessions.

| Piece | What it does |
|---|---|
| Recall over OpenCode | `mimir.recall` now searches OpenCode sessions from `~/.local/share/opencode/opencode.db` (user text, answers, compaction summaries) next to Claude Code and Codex sessions and every memory note |
| Shared memory | `mimir.remember` writes one note per fact to `~/.mimir/memory/<project>/`, in Claude Code's format with its own `MEMORY.md` index. Every OpenCode request gets Claude Code's index and its own for that folder, one short line per note (`mimir context <dir>` prints it) |
| Notes at the end | after 20 tool calls with no note saved and a passing or skipped gate, the plugin asks once per session for up to three notes |
| Pins | `mimir pin <file> [--repo DIR \| --everywhere]`, `mimir unpin`, `mimir pins`: the file goes into every request and survives compaction |
| Recording | on every idle the plugin runs `mimir record-session <id>`: one row per session in `~/.mimir/experience.db` (`opencode_sessions`), plus a skill draft from a verified change or a bench case draft (`~/.mimir/corpus-drafts/opencode-*.yaml`) from one that went wrong. Gate results, go vet failures and nudges go to `~/.mimir/opencode-events.jsonl`; the request log now carries the session id |
| Review | `mimir review-sessions [--days N] [--session ID] [--all] [--write]`: the sessions in a table, then problems by kind, recurring first, each with where its fix goes (a rule, a gate check, a checklist line, a bench case) |

Problem kinds: `left_machine`, `done_unverified`, `ended_failing`, `reviewer_not_ready`, `vet_failed`, `repeated_error`, `denied`, `codemode_misuse`, `long_session`, `never_checked`.

On the sessions so far it found the MSG-3106 run's problems without help: claimed done with no check, nine 404s on guessed Meta URLs, nine compactions, and Python sent to the JavaScript `execute` tool in two sessions. That last one is now a line in AGENTS.md.
