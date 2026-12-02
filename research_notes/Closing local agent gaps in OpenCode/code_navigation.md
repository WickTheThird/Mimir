# Local code navigation and repo mapping for a slow local model in OpenCode (Go monorepos, many sibling repos)

Context for the writer: target is Qwen3.6-27B in OpenCode on a 128 GB Mac, ~150-250 tok/s prompt reading, 64K context. Observed failure: a mapping tool was called without a repo and guessed two unrelated repos; the same session made ~93 file reads and ~74 greps and compacted 9 times. Everything below is local unless flagged CLOUD. Research date 2026-12-01; ~25 tool calls. Where a fact came only from a search-result summary rather than a fetched page, it is marked "(search snippet)".

## 1. gopls built-in MCP server (`gopls mcp`)

### Takeaway
gopls ships an experimental MCP server (since v0.20.0, July 2025) with a small, Go-specific tool set (`go_workspace`, `go_search`, `go_file_context`, `go_package_api`, `go_symbol_references`, `go_diagnostics`, `go_vulncheck`, plus `go_rename_symbol` from v0.21.0). It is the cheapest, most native fit for Go: one stdio command, no index to build, but it is scoped to one workspace (the directory/module it starts in) and does not cross module boundaries without a `go.work`.

### Cited Findings
- v0.20.0 (July 2025) introduced it: gopls "now includes an experimental built-in server for the Model Context Protocol (MCP), allowing it to expose a subset of its functionality to AI assistants in the form of MCP tools"; the team is "still experimenting with the best set of tools and instructions to provide." - [gopls v0.20.0 release notes](https://go.dev/gopls/release/v0.20.0)
- Two modes. Detached: `gopls mcp` runs a headless LSP session over stdin/stdout and sees only saved files on disk. Attached: `gopls serve -mcp.listen=localhost:8092` runs inside an active LSP session (shares memory, sees unsaved buffers) and exposes SSE at `http://localhost:8092/sessions/1`. Still labelled "experimental"; requires gopls v0.20+. - [gopls MCP docs](https://go.dev/gopls/features/mcp)
- Model instructions are NOT sent at MCP initialization; you must load them yourself: `gopls mcp -instructions > /path/to/contextFile.md`. Official client examples: Claude Code `claude mcp add gopls -- gopls mcp`; Gemini CLI extension with `"mcpServers": {"go": {"command": "gopls", "args": ["mcp"]}}` plus the instructions file as `GEMINI.md`. No OpenCode example. - [gopls MCP docs](https://go.dev/gopls/features/mcp)
- Tool names and prescribed workflow from the shipped instructions file: call `go_workspace` at the start of every session to learn layout (module, go.work workspace, or GOPATH); `go_vulncheck` after; read workflow = `go_search` (fuzzy search for types/functions/vars) -> `go_file_context` (intra-package declarations a file depends on, right after first reading a file) -> `go_package_api` (public API summary of a package, "especially for third-party or monorepo packages"); edit workflow = `go_symbol_references` before changing a symbol -> edit -> `go_diagnostics` on edited files after every change -> apply quick-fix diffs -> `go test` only on changed packages, not `./...`. - [gopls MCP instructions.md](https://raw.githubusercontent.com/golang/tools/master/gopls/internal/mcp/instructions.md)
- v0.21.0 (Dec 2025) added a `go_rename_symbol` tool (rename by name, e.g. `bytes.Buffer.WriteString`) and vulncheck support for agents (search snippet; several "forthcoming" drafts of the notes exist, so treat the final list as unconfirmed). - [gopls v0.21.0 release notes](https://go.googlesource.com/tools/+/6cbeeacfcd0b3bed4bb186e13df86bb3fbc720c0/gopls/doc/release/v0.21.0.md)
- Security surface: tools can read files and return contents, run the `go` command (may download modules from the Go proxy and write to Go caches), write gopls cache/config, upload telemetry if opted in; does not write to the source tree directly, though it may ask the client to apply edits. - [gopls MCP docs](https://go.dev/gopls/features/mcp)
- Multi-module scope: with a `go.work`, gopls treats several modules as one logical build; without one, "each module has its own scope, and features will not work across modules". Since v0.15.0 gopls infers builds from open files; tracking multiple builds costs more but is mitigated by caching. - [gopls workspace docs](https://tip.golang.org/gopls/workspace)
- Independent Go evidence for LSP-style navigation vs grep (not gopls-MCP specifically, but gopls-backed): agent-lsp's harness measured 5x fewer bytes on its own 15K-line Go repo and 34x on HashiCorp Consul (319K lines); interface-implementation lookup 1,002x and 1,813x, rename ~96-97x, multi-hop call chains 8x; refactor/dead-code near 1x. Grep baseline is a modelled workflow, not a recorded agent session; tokens are 4-bytes-per-token estimates; LSP startup excluded; grep for `Close` in Consul returned 1,156 matches of which 12 were real references. - [agent-lsp token-savings guide](https://raw.githubusercontent.com/blackwell-systems/agent-lsp/main/docs/guide/token-savings.md)

### Inferences
- Install/config for OpenCode (illustrative; built from documented OpenCode MCP fields `type`/`command`/`cwd`/`environment`/`enabled`/`timeout`, see section 4):
  ```jsonc
  // opencode.json in each repo, or global config
  {
    "$schema": "https://opencode.ai/config.json",
    "mcp": {
      "gopls": { "type": "local", "command": ["gopls", "mcp"], "enabled": true, "timeout": 120000 }
    }
  }
  ```
  Install: `go install golang.org/x/tools/gopls@latest`. Generate `gopls mcp -instructions > go-agent-instructions.md` and load it into the agent's standing instructions (AGENTS.md or OpenCode's instructions list) since gopls does not send them at init.
- Detached `gopls mcp` presumably takes its workspace from the process working directory (the docs show no `-dir` flag). Because OpenCode launches local MCP servers with a `cwd` that defaults to/resolves from the workspace, a per-repo gopls server naturally binds to the session's repo; this is exactly the "default to the session directory" behaviour the failing map tool lacked. Unverified: confirm by calling `go_workspace` in a sibling-repo session.
- For many sibling repos, one gopls-mcp per repo session is the simple path. Cross-repo references need a `go.work` at a parent directory (e.g. `go work init ./repoA ./repoB ...`) and launching gopls there; that increases gopls memory/CPU, which the 128 GB Mac can absorb.
- Token profile suits a 64K-context model: `go_package_api` and `go_file_context` return declaration summaries rather than file bodies, which directly replaces many of the observed ~93 reads; `go_symbol_references` replaces "grep then read each hit" loops, where the Consul `Close` example shows grep noise of ~100:1.
- Cold start on a large monorepo (package loading) is the main latency cost; attached mode avoids it only if an editor session already has gopls running.

### Gaps
- No published benchmark of `gopls mcp` itself vs grep for agents, and none with a small local model. The go.dev MCP page does not enumerate tool schemas; the list above comes from the instructions file (current master) and release-note drafts.
- No source found on gopls-mcp memory/latency on large monorepos, or on whether it honours MCP roots.

## 2. Serena (oraios/serena)

### Takeaway
Serena is a broader LSP-backed MCP toolkit (40+ languages, Go via gopls) with symbol tools (`find_symbol`, `get_symbols_overview`, `find_referencing_symbols`, `find_implementations`, `rename_symbol`, `replace_symbol_body`...), file/search tools, memories and project activation. It works with OpenCode as a generic stdio MCP server; the key for the observed failure is to start it with `--project-from-cwd` or `--project <path>` so the model never has to pick a project. Token-savings claims are anecdotal; there is no Serena-specific benchmark.

### Cited Findings
- Install: `uv tool install -p 3.13 serena-agent`, then `serena init` (optional `-b JetBrains` backend). "Serena v2 with the new REPL-based agent interface has been released." Supports "over 40 programming languages" via language servers; OpenCode is listed among supported terminal clients without specific instructions. Memory system can be disabled. No numeric benchmarks; the README cites an evaluation of ~20 routine tasks and agent testimonials. - [oraios/serena README](https://github.com/oraios/serena)
- Go "requires installation of `gopls`"; multiple language servers can run in parallel for polyglot projects; `serena download-ls-dependencies` pre-fetches language-server deps tied to the Serena version. No large-repo/monorepo performance guidance. - [Serena language support](https://oraios.github.io/serena/01-about/020_programming-languages.html)
- Tool inventory (symbol tools): `find_declaration`, `find_implementations`, `find_referencing_symbols`, `find_symbol`, `get_diagnostics_for_file`, `get_diagnostics_for_symbol` (optional), `get_symbols_overview`, `insert_after_symbol`, `insert_before_symbol`, `rename_symbol`, `replace_symbol_body`, `restart_language_server` (optional), `safe_delete_symbol`. File tools: `create_text_file`, `find_file`, `list_dir`, `read_file`, `replace_content`, `replace_in_files`, `search_for_pattern`, plus optional line tools. Config: `activate_project`, `get_current_config`. Memory: `write_memory`, `read_memory`, `list_memories`, etc. Workflow: `initial_instructions`, `onboarding`. Cross-project: `list_queryable_projects`, `query_project` (both optional; run a read-only tool against another project). Shell: `execute_shell_command`. Optional tools are disabled by default. - [Serena tools list](https://oraios.github.io/serena/01-about/035_tools.html)
- Project binding: `--project <path>` fixes the project for per-workspace setups ("will allow Serena to automatically activate the project"); `--project-from-cwd` is used with user-level/global configs, e.g. `serena start-mcp-server --context claude-code --project-from-cwd`; without either, the LLM must call `activate_project` ("Activate the current dir as project using serena"). Context `ide` is recommended for terminal clients and MCP IDEs to "reduce tool duplication". - [Serena client docs](https://oraios.github.io/serena/02-usage/030_clients.html)
- An OpenCode-specific write-up puts Serena in `opencode.jsonc` in the working directory, passing the project as the current directory and setting `PYTHONUNBUFFERED` (search snippet; snippet was partly garbled, WSL setup). - [Zenn article](https://zenn.dev/is0383kk/articles/430e4287ea1406)
- Evidence quality: an audit of Serena's source states no token-reduction benchmark harness exists and the README's efficiency claims are qualitative; community-reported savings of 50-90% have no methodology (search snippet). - [pantheon-org Serena analysis](https://pantheon-org.github.io/agentic-context/analysis/oraios-serena/)

### Inferences
- OpenCode config (illustrative, from documented flags + OpenCode MCP schema):
  ```jsonc
  {
    "mcp": {
      "serena": {
        "type": "local",
        "command": ["serena", "start-mcp-server", "--context", "ide", "--project-from-cwd"],
        "environment": { "PYTHONUNBUFFERED": "1" },
        "enabled": true,
        "timeout": 120000
      }
    },
    "tools": { "serena_execute_shell_command": false, "serena_create_text_file": false }
  }
  ```
  Disabling Serena's duplicates of OpenCode built-ins (shell, file write, possibly `read_file`/`list_dir`/`search_for_pattern`) shrinks the tool list the 27B model must reason over; the `ide` context is meant to do part of this.
- For Go only, Serena's symbol tools overlap heavily with gopls-mcp (both use gopls). Serena adds: name-path symbol lookup with body/no-body control, per-file symbol overviews, symbol-level edits, memories, and polyglot coverage (useful if sibling repos include TS/Python). Overhead: Python process + language server per language + larger tool schema in every prompt (prefix-cached, but it still consumes 64K budget).
- `query_project` / `list_queryable_projects` are the only Serena mechanism found for reading a sibling repo without switching the active project; both are optional and off by default.
- Risk for a small model: Serena's own instructions and ~30 tools add prompt length; the `onboarding` flow writes memories by reading many files, which on a slow model costs a lot up front.

### Gaps
- No measured token savings or accuracy for Serena with any model, let alone a 27B local model.
- No first-party OpenCode instructions; whether OpenCode's launch directory reliably equals the session project for `--project-from-cwd` is unverified (see section 4).
- Exact current tool defaults per context (`ide` vs `agent`) were not listed on the tools page.

## 3. Other local options: embeddings indexes, ast-grep, repo maps, ctags/zoekt, and evidence on savings

### Takeaway
There is a spread of local tools: lexical indexes (zoekt-based MCPs, code-index-mcp), structural search (ast-grep MCP), embeddings indexes that can use Ollama (cocoindex-code, codebase-mcp), and ranked repo maps (Aider). Evidence is thin and mostly author-run; the one honest head-to-head found shows tuned grep beating a code-intelligence MCP on F1 while the MCP used ~3x fewer tokens and 1 call vs ~12. For a small model the strongest-evidenced lever is symbol/LSP navigation, not embeddings.

### Cited Findings
**Benchmarks on savings and accuracy**
- 60 hand-verified retrieval tasks on two JS/TS repos (by the author of sverklo, a local MCP with a symbol graph + local ONNX embeddings): naive grep F1 0.35 / 15,814 input tokens / 7.6 calls; tuned grep F1 0.67 / 731 tokens / 11.8 calls; sverklo F1 0.58 / 255 tokens / 1.0 call. Per category: definition lookup sverklo best (0.75); reference finding tuned grep best (0.81); file dependencies sverklo best (0.86); dead code sverklo 0.02. "A tuned grep beat my MCP code-intelligence server on F1 by 9 points." - [DEV: benchmarked code retrieval on 60 tasks](https://dev.to/nike-17/i-benchmarked-code-retrieval-for-ai-coding-agents-on-60-tasks-f9h)
- LSP vs grep/read (agent-lsp harness): 2x-34x fewer bytes per codebase, Go 5x and 34x; see section 1 for caveats. - [agent-lsp token-savings guide](https://raw.githubusercontent.com/blackwell-systems/agent-lsp/main/docs/guide/token-savings.md)
- jCodeMunch claims 95% average token reduction vs naive file reading across 15 tasks on 3 repos (search snippet; vendor-authored, baseline is naive reading). - [DEV: 95% token reduction](https://dev.to/jgravelle/bringing-the-receipts-95-ai-llm-token-savings-1eni)

**Repo maps**
- Aider's repo map: a concise map of key classes/functions with signatures, built from a file dependency graph ranked by a graph-ranking algorithm, including only the most-referenced identifiers; `--map-tokens` budget defaults to 1k tokens and expands when no files are in chat. No quantitative effectiveness data on the page. - [Aider repo map docs](https://aider.chat/docs/repomap.html)

**Lexical / ctags / zoekt (local)**
- zoekt-mcp (PyPI): tools `search_code`, `list_repos`, `get_file`; needs a running zoekt-webserver (Docker Compose provided) (search snippet). - [zoekt-mcp](https://pypi.org/project/zoekt-mcp/)
- trond Code Index (Go): local MCP for macOS/Linux, `index_directory` tool, Zoekt query syntax, "compact grep-like output to minimize context window usage", `CODE_INDEX_DIR` to relocate the index (search snippet). - [trond code-index-mcp](https://lobehub.com/mcp/trond-code-index-mcp)
- Codebeam: single self-contained binary, local-first, web UI + MCP + JSON API combining lexical (Zoekt), symbol (ctags) and structural (ast-grep) search (search snippet; maturity unknown). - [Codebeam](https://awesome.ecosyste.ms/projects/github.com%2Fclement-tourriere%2Fcodebeam)
- divar-ir zoekt-mcp needs `ZOEKT_API_URL` to a running Zoekt server (search snippet). - [divar-ir zoekt-mcp](https://lobehub.com/en/mcp/divar-ir-zoekt-mcp)
- code-index-mcp (johnhuang316): `uvx code-index-mcp`; tools `set_project_path`, `refresh_index`, `build_deep_index`, `search_code_advanced`, `find_files`, `get_file_summary` (needs deep index), file-watcher tools; project set via `--project-path` arg or `set_project_path`; dedicated tree-sitter parsing for Go (struct methods, receivers); search backend auto-detects ugrep/ripgrep/ag/grep; no embeddings; no mention of MCP roots. - [code-index-mcp](https://github.com/johnhuang316/code-index-mcp)

**Structural**
- ast-grep MCP: `find_code` (single-node pattern, e.g. `find_code(pattern="class $NAME", max_results=20)`) and `find_code_by_rule` (YAML rules); Rust port runs `ast-grep-mcp-server` over stdio with `output_format` and `max_results`; official Python project runs via `uvx`; Docker Hub variant exposes a single `ast-grep` tool; implementations differ (search snippet). - [ast-grep-mcp README](https://cdn.jsdelivr.net/gh/ast-grep/ast-grep-mcp@main/README.md); [ast-grep-mcp Rust crate](https://docs.rs/crate/ast-grep-mcp/latest)

**Embeddings (local, Ollama-capable)**
- cocoindex-code: MCP server, SQLite index, default local SentenceTransformers, documented Ollama option `ollama/nomic-embed-text`; switching models requires re-indexing; also supports remote providers via LiteLLM (CLOUD only if configured) (search snippet). - [cocoindex-code on PyPI](https://pypi.org/project/cocoindex-code/0.2.6/)
- codebase-mcp (Ravenight13): tree-sitter + Ollama `nomic-embed-text` + PostgreSQL/pgvector; tools `search_code`, `index_repository`; heaviest setup (search snippet). - [codebase-mcp](https://github.com/Ravenight13/codebase-mcp)
- semantic-search-mcp: fully local, FastEmbed with a Jina code embedding model, tree-sitter chunks, SQLite vector store (search snippet). - [semantic-search-mcp](https://pypi.org/project/semantic-search-mcp/)
- CLOUD flag: ViperJuice Code-Index-MCP (index-it-mcp) is local-first for tree-sitter (48 languages) but its semantic search requires a Voyage AI API key (search snippet). - [index-it-mcp](https://pypi.org/project/index-it-mcp/)

### Inferences
- For "which repo / which files" (the step that failed), a cheap lexical index across all sibling repos (zoekt-style, `list_repos` + `search_code` with compact output) is the most direct fix: it answers "where does this identifier live" across repos in one call, which LSP tools scoped to one module cannot. Embeddings help for vague natural-language tickets, but no evidence was found that they beat lexical + symbol search for small models, and they add an index-freshness problem.
- For "which symbols inside the repo", gopls-mcp/Serena replace read loops; for structural patterns (e.g. all handlers with a given signature) ast-grep is more precise than regex grep.
- An Aider-style ranked map capped at ~1k tokens is the established pattern for giving a small-context model a whole-repo overview; MIMIR's own code-built map plays this role, and its failure was repo selection, not map content.
- The sverklo numbers suggest a design rule for a 64K, slow model: the win is fewer calls and fewer tokens per answer, not higher recall; keep a grep fallback for reference-finding and dead-code questions.

### Gaps
- No benchmark found that measures any of these tools with a ~27B local model, or on Go monorepos with many sibling repos.
- Maintenance status, licences and Go quality of most small MCPs (trond Code Index, Codebeam, cocoindex-code) were not verified beyond listings.
- No benchmark of embeddings-based code search vs LSP/lexical for agents was found.

## 4. How OpenCode decides the working repo, and how an MCP server learns the client's directory (roots)

### Takeaway
OpenCode added MCP roots support in v1.17.7 (2026-06-14: "MCP servers can now receive the current workspace as a client root"), and local MCP servers also get a `cwd` that resolves from the workspace. But the MCP spec deprecated Roots in protocol 2026-07-28 and tells servers to take directories via tool parameters or server configuration instead. The robust pattern is: launch the server per session with the workspace as its working directory/arg, default every tool's `repo` parameter to it, and treat roots as an optional extra signal.

### Cited Findings
- OpenCode v1.17.7 (June 14, 2026) changelog headline: "MCP servers can now receive the current workspace as a client root". No details on which directory is sent or whether `roots/list_changed` is supported. - [OpenCode v1.17.7 changelog](https://opencode.ai/changelog/v1.17.7.md)
- OpenCode local MCP schema: `type: "local"`, `command` (array), `cwd` ("Working directory for the MCP server process", relative paths resolve from the workspace), `environment`, `enabled`, `timeout` (ms, "including tool calls"; default 30000 for connecting/fetching tools). Tools are prefixed with server name and can be disabled globally with globs (`"mymcpservername_*": false`) and re-enabled per agent. - [OpenCode MCP servers docs](https://opencode.ai/docs/en/mcp-servers)
- MCP Roots deprecated: "The Roots feature is deprecated as of protocol version `2026-07-28` (SEP-2577)... New implementations SHOULD NOT adopt it; existing implementations SHOULD migrate to passing directories or files via tool parameters, resource URIs, or server configuration." In that revision, clients declare `roots` in per-request `_meta.io.modelcontextprotocol/clientCapabilities`, and servers obtain roots via an `InputRequiredResult` containing `roots/list` during a tool call; roots are `file://` URIs, informational, not access control. - [MCP spec 2026-07-28 Roots](https://modelcontextprotocol.io/specification/2026-07-28/client/roots)
- In the older (2025-06-18) spec, clients declare the `roots` capability at initialization and servers call `roots/list` (search snippet summary of the spec). - [MCP spec 2025-06-18 Roots](https://modelcontextprotocol.io/specification/2025-06-18/client/roots)
- Other clients do this too: goose shares the session working directory with roots-aware MCP extensions (search snippet). - [goose MCP roots guide](https://goose-docs.ai/docs/guides/mcp-roots)
- OpenCode LSP: "LSP is disabled by default"; `"lsp": true` enables all built-ins, `"lsp": {}` keeps built-ins while overriding; per-server `command`, `extensions`, `env`, `initialization`, `disabled`; gopls is built in for `.go` and needs the `go` command; LSP is used to feed "diagnostics as feedback for the agent", and the docs caution it "is not always a net positive". - [OpenCode LSP docs](https://opencode.ai/docs/lsp)
- An env var `OPENCODE_EXPERIMENTAL_LSP_TOOL` exists but is undocumented; a user asked what it does (Apr 21, 2026) and got no answer; a maintainer replied only "LSP is disabled by default" (Aug 3, 2026). - [OpenCode issue #23566](https://github.com/anomalyco/opencode/issues/23566)
- OpenCode's current tools page lists `read`, `glob`, `grep`, `edit`, `write`, `patch`, `shell`, `webfetch`, `websearch`, `question`, `skill`, `subagent`, `execute` (Code Mode) and others, and no `lsp` tool; `glob` searches the current directory unless `path` is given; `grep` default limit 100 matching lines; `read` limited to 2,000 lines / 50 KiB per page. - [OpenCode tools docs](https://opencode.ai/docs/tools)

### Inferences
- Pattern to stop "map called without a repo -> guessed two unrelated repos":
  1. Launch per-session: rely on OpenCode starting local MCP servers in the workspace (`cwd`), and have the server read `os.getcwd()` (or an explicit `--project` / `--repo` arg) at startup as the default repo. This works regardless of roots deprecation.
  2. Make `repo` optional in every tool schema and default it to that directory; when the model passes a repo name, resolve it against a known registry of sibling repos and reject unknown names with the list of valid ones instead of fuzzy-guessing.
  3. Optionally, if the client declared `roots`, call `roots/list` and prefer that over cwd; log both to catch mismatches. Do not make correctness depend on it, since the spec now says new implementations should not adopt roots and OpenCode's details (which directory, change notifications) are undocumented.
  4. Echo the resolved repo path in every tool result header so the model and the transcript make the binding visible (this addresses the "silent failure shape" where wrong-repo and right-repo output look alike).
- Serena's `--project-from-cwd` and gopls-mcp's implicit cwd workspace already follow pattern 1; code-index-mcp needs `--project-path` in the command to avoid a `set_project_path` call by the model.
- Global OpenCode config with per-repo launch is preferable to `opencode.json` copied into each sibling repo, provided cwd really follows the session; verify once with a tool that echoes its cwd.
- Since OpenCode LSP is off by default, enabling `"lsp": true` (or just gopls) gives post-edit diagnostics for free; whether the agent also gets navigation from LSP depends on the undocumented experimental flag, so gopls-mcp is the documented route for navigation.

### Gaps
- Not found: OpenCode source/PR for the roots feature, which directory it sends (project root vs session directory vs worktree), whether it updates roots on directory change, and which MCP protocol version OpenCode v2 negotiates.
- Not found: how OpenCode v2 picks the project root for a session (git root vs launch dir) in its own docs; the LSP page does not describe root detection.
- `OPENCODE_EXPERIMENTAL_LSP_TOOL` behaviour and operations remain undocumented in sources found.
