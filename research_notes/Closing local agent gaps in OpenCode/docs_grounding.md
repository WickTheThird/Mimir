# Grounding a local coding agent in correct third-party API docs, and keeping the found facts through compaction

Research date: 2026-12-01. Scope: docs MCP servers, local docs indexers, llms.txt and offline docsets, fact pinning across compaction, spec-first patterns. Target: Qwen3.6-27B at 64K context in OpenCode (installed locally: `opencode v2.0.29`, config at `~/.config/opencode/opencode.json`, read only, not modified).

Headline test result (run during this research, 2026-12-01): the exact page the agent failed to find is reachable in one deterministic step. Meta publishes an llms.txt index whose entries are `.md` URLs, and the `.md` for "Partner-led business verification" contains `end_business_id` and `business_documents[]` verbatim. Context7 also returned the correct curl block on the first query. The failure was a retrieval-path problem (guessing HTML URLs, empty web search), not missing documentation.

## Context7 (Upstash): how it works, cloud vs self-host, coverage of Meta Graph / WhatsApp, privacy

### Takeaway
Context7 is a hosted cloud service with an open-source (MIT) MCP shim and a proprietary backend; self-hosting exists only as an enterprise on-premise deal. It does cover the WhatsApp Business Platform (indexed from Meta's own llms.txt, updated 2026-11-19), and a live query returned the correct `self_certify_whatsapp_business` request with `end_business_id` and `business_documents[]`. Every query leaves the Mac, so it is a CLOUD dependency and must be flagged.

### Cited Findings
- Two tools: `resolve-library-id(libraryName, query)` and `query-docs(libraryId, query, language?)`; there is also a `ctx7` CLI (`ctx7 library <name> <query>`, `ctx7 docs <libraryId> <query>`) and `npx ctx7 setup --opencode` installs it into OpenCode. Node 22.13+ required for the CLI - [upstash/context7 README](https://github.com/upstash/context7)
- Backend is proprietary: the README says the "API backend, parsing engine, and crawling engine" are "private and not part of this repository"; the MCP server code is MIT - [upstash/context7](https://github.com/upstash/context7)
- Content is community-contributed; Context7 "cannot guarantee the accuracy, completeness, or security" of library docs - [upstash/context7](https://github.com/upstash/context7)
- Free API key is "recommended" for higher rate limits; no numeric limits published in the README - [upstash/context7](https://github.com/upstash/context7)
- Self-hosted / on-premise is an Enterprise offering: custom `--base-url` pointing to the deployment's Streamable HTTP endpoint; hosted OAuth, local stdio and CLI-query mode are not available for on-prem; contact context7@upstash.com - [Context7 on-premise docs](https://context7.com/docs/enterprise/on-premise), [Upstash blog: Context7 Enterprise](https://upstash.com/blog/context7-enterprise)
- Privacy claims (hosted): only MCP-formulated search queries reach the Context7 API, prompts and code stay with the assistant, and source code / original prompts are not stored; runs on Upstash infra described as SOC 2 Type II; customer inputs not used for training/marketing without consent - [Context7 data privacy](https://context7.com/docs/security/data-privacy), [Context7 security](https://context7.com/docs/resources/security), [Upstash Context7 addendum (PDF)](https://upstash.com/trust/context7addendum.pdf)
- Coverage check (live, 2026-12-01, `GET https://context7.com/api/v2/libs/search?libraryName=whatsapp`): top hit `/llmstxt/developers_facebook_business-messaging_whatsapp_llms_txt`, title "WhatsApp Business Platform", 6,217 snippets, ~1.16M tokens, trust 9.6, last update 2026-11-19. Other hits: `/websites/faq_whatsapp`, `/websites/whapi_readme_io_reference` (third-party Whapi), `/piusalfred/whatsapp` (unofficial Go client), `/crenspire/laravel-whatsapp` - [Context7 search API](https://context7.com/api/v2/libs/search?libraryName=whatsapp&query=business%20verification)
- Effect test (live, 2026-12-01, unauthenticated): `GET https://context7.com/api/v2/context?libraryId=/llmstxt/developers_facebook_business-messaging_whatsapp_llms_txt&query=partner-led business verification self_certify_whatsapp_business` returned 6.4 KB whose first block is `POST /<BUSINESS_PORTFOLIO_ID>/self_certify_whatsapp_business` with `-F 'end_business_id=...'` and `-F 'business_documents[]=@...'`, sourced to the partner-led-business-verification page, plus "up to 3 business documents (each max 5 MB" and the GET submissions call needing `fields` including `end_business_id` - [Context7 context API](https://context7.com/api/v2/context?libraryId=/llmstxt/developers_facebook_business-messaging_whatsapp_llms_txt&query=partner-led%20business%20verification)
- OpenCode remote config for Context7 (V2 docs): `"type": "remote"`, `"url": "https://mcp.context7.com/mcp"`, `"oauth": false`, header `CONTEXT7_API_KEY: "{env:CONTEXT7_API_KEY}"`; CLI `opencode mcp add context7 --url https://mcp.context7.com/mcp` - [OpenCode MCP servers docs](https://opencode.ai/docs/mcp-servers/)

Snippet in the installed V2 shape (matches the user's existing `mcp.servers` block):
```json
{
  "mcp": {
    "servers": {
      "context7": {
        "type": "remote",
        "url": "https://mcp.context7.com/mcp",
        "oauth": false,
        "headers": { "CONTEXT7_API_KEY": "{env:CONTEXT7_API_KEY}" }
      }
    }
  }
}
```
CLOUD FLAG: every `resolve-library-id` / `query-docs` call sends the agent-written query text to context7.com (Upstash). Code is not sent unless the model pastes it into the query.

### Inferences
- For the specific Meta failure, Context7 alone would have fixed it in one or two tool calls. But since Context7's WhatsApp entry is itself built from Meta's public llms.txt, a fully local path (fetch llms.txt, follow `.md`) gets the same content with zero cloud traffic.
- Because the query is model-written, a small local model may put code or identifiers into it; if privacy matters, restrict it via OpenCode permissions or prefer the local route. The README notes the tool descriptions can be edited in a fork to steer what goes into `query`.
- Third-party entries (Whapi, unofficial Go client) rank near the official one; the agent must pick the `/llmstxt/developers_facebook...` ID, otherwise it can ground on a non-Meta API with different field names.

### Gaps
- No published rate-limit numbers for the free tier; not found.
- No documentation of what, if anything, an on-prem Context7 sends back to Upstash.
- Did not test via the MCP endpoint itself (tested the REST API the MCP server calls).

## Local docs indexers (scrape once, index locally, serve via MCP)

### Takeaway
arabold/docs-mcp-server ("Grounded Docs MCP Server", MIT, v3.5.0 released 2026-11-22, ~1.9k stars) is the strongest fully local option: SQLite index, Ollama embeddings via its OpenAI-compatible path, Playwright rendering for JS-heavy pages, llms.txt awareness, read-only MCP mode, and a `fetch_url` tool that turns any page into Markdown without indexing. Telemetry to PostHog is ON by default and must be turned off.

### Cited Findings
- Describes itself as "an open-source alternative to Context7, Nia and Ref.Tools"; indexes websites, GitHub repos, npm, PyPI and local folders; serves MCP (stdio or Streamable HTTP at `http://localhost:6280/mcp`), a CLI and a web UI on port 6280; index stored in local SQLite; requires Node 22.14+ or Docker - [arabold/docs-mcp-server README](https://github.com/arabold/docs-mcp-server)
- Release metadata: latest `v3.5.0` published 2026-11-22, last push 2026-11-22, 1,930 stars, MIT - [GitHub API repo](https://api.github.com/repos/arabold/docs-mcp-server), [latest release](https://github.com/arabold/docs-mcp-server/releases/latest)
- Without an embedding model, search is full-text only; embeddings computed at index time, re-scrape with `--replace` to add vectors later - [README](https://github.com/arabold/docs-mcp-server)
- Ollama setup (quoted from docs): `ollama pull nomic-embed-text`, then `OPENAI_API_KEY="ollama" OPENAI_API_BASE="http://localhost:11434/v1" DOCS_MCP_EMBEDDING_MODEL="nomic-embed-text:latest" npx @arabold/docs-mcp-server@latest`. Model names with Ollama tags need no `openai:` prefix. LM Studio works the same with `http://localhost:1234/v1` - [Embedding models guide](https://github.com/arabold/docs-mcp-server/blob/main/docs/guides/embedding-models.md)
- Document text goes only to the configured embedding provider; with Ollama it stays on the machine - [README](https://github.com/arabold/docs-mcp-server)
- Telemetry: "on by default in release builds", sent to PostHog; disable with `--no-telemetry`, `DOCS_MCP_TELEMETRY=false`, or `app.telemetryEnabled: false`; errors are sanitized of URLs/paths/tokens before sending - [Telemetry doc](https://github.com/arabold/docs-mcp-server/blob/main/docs/infrastructure/telemetry.md)
- JS-heavy sites: `AutoDetectFetcher` falls back from plain HTTP to a Chromium `BrowserFetcher` on a challenge, TLS failure, 403 or 429; rendering runs in `playwright` and `auto` scrape modes (`auto` continues with raw HTML if rendering fails, `playwright` fails the page); hash routes force Playwright; `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` / `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1` control the browser install - [Content processing](https://github.com/arabold/docs-mcp-server/blob/main/docs/concepts/content-processing.md), [Configuration](https://github.com/arabold/docs-mcp-server/blob/main/docs/setup/configuration.md)
- Crawl defaults: up to 1000 pages, 3 links deep, `--scope subpages`; include/exclude patterns, custom headers and `--scrape-mode` available; `fetch-url <url>` prints one page as Markdown without indexing - [Basic usage](https://github.com/arabold/docs-mcp-server/blob/main/docs/guides/basic-usage.md)
- CLI: `npx @arabold/docs-mcp-server@latest scrape react https://react.dev/reference/react`; `search react "useEffect cleanup" --output yaml`; `scrape` refuses an existing version unless `--replace`, or use `refresh` - [README](https://github.com/arabold/docs-mcp-server)
- MCP tools: `search_docs(library, query, version, limit=5)`, `read_page(library, pathOrUrl, version, startChunk, maxChars=30000)`, `list_pages`, `list_libraries`, `find_version`, `fetch_url(url)`, `scrape_docs(url, library, version, maxPages, maxDepth, scope, includePatterns, excludePatterns, ...)`, `refresh_version`, job tools, `remove_docs`. `--read-only` / `DOCS_MCP_READ_ONLY=true` exposes only the six read tools - [MCP clients guide](https://github.com/arabold/docs-mcp-server/blob/main/docs/guides/mcp-clients.md)
- The project's own OpenCode snippet uses the V1 shape (`"mcp": {"docs-mcp-server": {"type": "local", "command": [...], "enabled": true}}`), while OpenCode's current docs use `mcp.servers.<name>` with `disabled` instead of `enabled` and a `timeout` object (`startup`, `catalog`, `execution` in ms; defaults 30s/30s/12h) - [docs-mcp-server MCP clients guide](https://github.com/arabold/docs-mcp-server/blob/main/docs/guides/mcp-clients.md), [OpenCode MCP servers docs](https://opencode.ai/docs/mcp-servers/)
- OpenCode notes MCP tools consume model context; by default tools are grouped per server ("Code Mode"), `"codemode": false` exposes them natively; server instructions are injected into the system prompt in `<mcp_instructions>`; permissions can hide tools by pattern such as `context7_*` - [OpenCode MCP servers docs](https://opencode.ai/docs/mcp-servers/)
- Other local/offline options found: Kapeli/dash-mcp-server (official Dash bridge, MIT, 192 stars, last push 2026-07-31, macOS, needs Dash + downloaded docsets); codybrom DocsetMCP (unofficial, reads Dash docsets, Python 3.10+, uv); katsulau/devdocs-mcp (Docker Compose running a local DevDocs plus MCP); `@madhan-g-p/devdocs-mcp-server` (lazy: fetches from devdocs.io first time, then cached) - [GitHub API Kapeli/dash-mcp-server](https://api.github.com/repos/Kapeli/dash-mcp-server), [DocsetMCP on PyPI](https://pypi.org/project/docsetmcp/0.3.2/), [katsulau/devdocs-mcp](https://github.com/katsulau/devdocs-mcp), [socket.dev listing](https://socket.dev/npm/package/@madhan-g-p/devdocs-mcp-server)

Snippet for the installed OpenCode V2 shape (local stdio, Ollama embeddings, read-only, no telemetry). Index once from a terminal with `scrape` (write mode), then let the agent use read-only:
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
Index command for the Meta case (run by the operator, local only):
```bash
DOCS_MCP_TELEMETRY=false OPENAI_API_KEY=ollama OPENAI_API_BASE=http://localhost:11434/v1 \
DOCS_MCP_EMBEDDING_MODEL=nomic-embed-text:latest \
npx @arabold/docs-mcp-server@3.5.0 scrape whatsapp \
  https://developers.facebook.com/documentation/business-messaging/whatsapp/llms.txt
```
(Unverified: whether `scrape` follows the `.md` links listed in an llms.txt as a start URL; the README only says it "looks for llms.txt files". Alternative: `--include-patterns` on the docs path, or `fetch_url` per page.)

### Inferences
- With Ollama already serving Qwen, nomic-embed-text adds a small second model; Ollama on this machine serves qwen3.6 one request at a time (repo commit d1dbb75), so embedding at index time may queue behind generation. Index outside agent sessions.
- `fetch_url` alone (no index) already covers the observed failure if the agent is given the right URL; the index matters more for "which page has field X" questions.
- Pin the npm version (`@3.5.0`) rather than `@latest` so the tool surface does not change under a measured setup.

### Gaps
- No performance numbers (index time, query latency, RAM) for a Mac found in the docs; the repo has a `docs/guides/benchmarking.md` that was not read.
- Not tested end to end here (running npx would install third-party code and Playwright Chromium; left to the operator).
- Whether developers.facebook.com HTML pages render under Playwright without login walls was not tested; the `.md` route makes this moot for Meta.

## llms.txt / llms-full.txt for Meta and others; DeepWiki; devdocs / Dash offline

### Takeaway
Meta now publishes a root `developers.facebook.com/llms.txt` that links per-product llms.txt indexes (WhatsApp guides, WhatsApp API reference, Marketing API reference, Messenger, Instagram, Pages, Login, a "Meta MCP" section and more), and every entry is a `.md` URL. This is the cheapest, fully local-compatible fix: give the agent the root llms.txt URL and a rule "find the page in llms.txt, fetch its `.md`". `llms-full.txt` for WhatsApp does not exist (returns an HTML app shell). DeepWiki is cloud and covers GitHub repos, not vendor docs.

### Cited Findings
- `https://developers.facebook.com/llms.txt` (HTTP 200, 6 KB on 2026-12-01) lists per-product indexes including WhatsApp "All Guides & Docs llms.txt" and "API References llms.txt" (`.../whatsapp/reference/llms.txt`), WhatsApp Flows, Messenger, Instagram, Pages API, Ads and Commerce (Marketing API reference), Facebook Login, App Development, "Meta MCP Guides & Documentation" (`/documentation/mcp/llms.txt`), Meta Business Agent, Threads, SDKs - [Meta root llms.txt](https://developers.facebook.com/llms.txt)
- WhatsApp guides llms.txt: 405 lines, ~330 links, ~40 sections; line 250 is `[Partner-led business verification](https://developers.facebook.com/documentation/business-messaging/whatsapp/solution-providers/partner-led-business-verification.md)` - [WhatsApp llms.txt](https://developers.facebook.com/documentation/business-messaging/whatsapp/llms.txt)
- The `.md` page (14 KB) contains the real request: `curl 'https://graph.facebook.com/v27.0/<BUSINESS_PORTFOLIO_ID>/self_certify_whatsapp_business'` with `-F 'end_business_id=...'` and repeated `-F 'business_documents[]=@...'`, plus `self_certified_whatsapp_business_submissions?fields=end_business_id=...` and `?fields=verification_status` - [Partner-led business verification .md](https://developers.facebook.com/documentation/business-messaging/whatsapp/solution-providers/partner-led-business-verification.md)
- Quirk: the `.md` and llms.txt responses are wrapped in `<html><pre data-testid="developer-docs-markdown-page">` with HTML entities (`&#039;`, `&lt;`, `&quot;`), so a raw `curl` needs HTML-unescaping before grep for `<BUSINESS_PORTFOLIO_ID>`-style tokens - observed directly on [the .md page](https://developers.facebook.com/documentation/business-messaging/whatsapp/solution-providers/partner-led-business-verification.md)
- `.../whatsapp/llms-full.txt` returned HTTP 200 but a 962 KB Facebook HTML app shell with zero occurrences of `end_business_id`, i.e. not a real llms-full file - [requested URL](https://developers.facebook.com/documentation/business-messaging/whatsapp/llms-full.txt)
- Meta's official OpenAPI repo (now `meta/openapi`, formerly `facebook/openapi`, MIT, 214 stars, last push 2026-08-11) contains a single file `business-messaging-api_v23.0.yaml` (1.1 MB); it has no `self_certify`, `end_business_id` or `business_documents`, while the docs use Graph `v27.0` - [meta/openapi](https://github.com/meta/openapi), [raw spec](https://raw.githubusercontent.com/meta/openapi/main/business-messaging-api_v23.0.yaml)
- DeepWiki MCP: "free, remote, no-authentication-required service" at `https://mcp.deepwiki.com/mcp`; tools `read_wiki_structure`, `read_wiki_contents`, `ask_wiki_question`; public GitHub repos only - [DeepWiki MCP docs](https://docs.devin.ai/work-with-devin/deepwiki-mcp)
- Dash docset servers are macOS-only and need Dash plus downloaded docsets; DevDocs servers are cross-platform (Docker Compose local DevDocs, or lazy cache from devdocs.io) - [Kapeli/dash-mcp-server](https://github.com/Kapeli/dash-mcp-server), [DocsetMCP](https://pypi.org/project/docsetmcp/0.3.2/), [katsulau/devdocs-mcp](https://github.com/katsulau/devdocs-mcp)

### Inferences
- Root cause of the 10 x 404: the model guessed legacy `/docs/whatsapp/...` style URLs; Meta's current docs tree is `/documentation/business-messaging/whatsapp/...`, discoverable only from an index. A skill/AGENTS.md line "For Meta APIs, start at developers.facebook.com/llms.txt; fetch `.md` URLs only" removes guessing.
- A tiny local MCP tool (or a MIMIR tool) `docs_lookup(vendor, terms)` that downloads the vendor llms.txt, ranks entries by title match, fetches the `.md`, unescapes HTML and returns only the matching section would be fully local, deterministic and cheap in a 64K window. This mirrors MIMIR's "code computes evidence, model writes narrative" method.
- OpenAPI specs are not a reliable fact source for newer Meta endpoints (v23 spec vs v27 docs, endpoint absent).
- Dash/DevDocs cover mainstream language/framework docs, not vendor REST APIs like Meta Graph; they do not help this failure class.

### Gaps
- Did not survey llms.txt availability for other vendors in this run (Stripe, Twilio, etc.); only Meta was verified.
- Did not read Meta's "Meta MCP" docs section; it may be a Meta-hosted MCP server (cloud) and was not evaluated.

## Keeping found facts through compaction

### Takeaway
Both Anthropic and Manus recommend writing facts to files outside the context and re-reading them; neither publishes a controlled measurement, the evidence is qualitative/production experience. In OpenCode V2 the most robust pin is a file OpenCode itself re-injects: an upward-discovered `AGENTS.md` (or a configured `instructions` entry), which becomes the post-compaction baseline and is re-sent automatically when edited mid-session. Compaction keeps only ~15K recent tokens beside a summary by default, which is why a fetched doc page vanished.

### Cited Findings
- Anthropic (2025-09-29): structured note-taking means the agent "regularly writes notes persisted to memory outside of the context window"; the Claude-plays-Pokemon agent keeps tallies across "thousands of game steps" and after resets reads its own notes and continues; compaction in Claude Code keeps "architectural decisions, unresolved bugs, and implementation details"; tool-result clearing is the "lightest touch"; just-in-time retrieval keeps lightweight identifiers (paths, URLs) and loads data at runtime. No quantitative results given - [Anthropic: Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
- Manus (Yichao "Peak" Ji, 2025-07-18): agent rewrites `todo.md` throughout ~50-tool-call tasks so the plan sits at the end of context ("recitation") to avoid lost-in-the-middle; file system as unlimited, persistent context; "restorable compression": drop page content but keep the URL, drop document content but keep the path; keep errors in context so the model avoids repeating them - [Manus: Context Engineering for AI Agents](https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus)
- OpenCode V2 compaction: `compaction.auto` (default true), `background` (true), `keep.tokens` (15000 recent tokens kept beside summary), `buffer` ("15%", min 16k); summary covers objective, decisions, completed/active work, blockers, next moves, relevant files; long tool output in the kept section is shortened; only knob for the summarizer is `agents.compaction.model`; "the current versions of your instruction files become the session's baseline" - [OpenCode compaction docs](https://opencode.ai/docs/compaction.md)
- OpenCode instructions: global `~/.config/opencode/AGENTS.md`, project `AGENTS.md` up to the project root, nested ones loaded on read; `CLAUDE.md` fallback; editing a global or upward-discovered AGENTS.md mid-session makes OpenCode add "an instruction update" before the next model request; nested-file edits are not detected after load; `instructions` array entries (paths, globs, URLs) load after AGENTS.md - [OpenCode instructions docs](https://opencode.ai/docs/instructions.md); CONFLICT: a search summary of the v2 docs claimed V2 "parses the `instructions` array but does not resolve its entries" - [v2.opencode.ai instructions](https://v2.opencode.ai/docs/instructions) (not fetched directly; treat as unconfirmed)
- OpenCode PR #30979 fixed a loader that re-attached AGENTS.md/CLAUDE.md after prune because compacted read records were skipped - [anomalyco/opencode PR 30979](https://github.com/anomalyco/opencode/pull/30979)
- The installed config has no `compaction` and no `instructions` key; skills `mimir-fix`, `mimir-live`, `mimir-ticket`, `mimir-verify` and an `AGENTS.md` exist in `~/.config/opencode/` - local inspection of `/Users/filipb/.config/opencode/` (read only)
- Local memory MCP servers exist: basicmachines-co/basic-memory (AGPL-3.0, ~4.8k stars, pushed 2026-12-01) and the reference `memory` server in modelcontextprotocol/servers - [GitHub API basic-memory](https://api.github.com/repos/basicmachines-co/basic-memory), [modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers)

### Inferences
- For a 27B model, an extra memory MCP is weaker than a plain file the harness re-injects: a memory server requires the model to decide to call "recall" after compaction, which is exactly the step a weak model skips. AGENTS.md re-injection is harness-driven, not model-driven.
- Concrete pattern: on finding an external API fact, the agent (or a MIMIR tool, by code) appends to a repo file such as `docs/external/<vendor>-<endpoint>.md` the source `.md` URL, method, path, version and exact field names, and the project `AGENTS.md` carries one line "Before writing code against an external API, read docs/external/*.md; field names there are authoritative." Per Manus "restorable compression", the URL is what must survive; the page can be refetched.
- Raising `compaction.keep.tokens` above 15000 in a 64K window buys little; pinning facts is cheaper than keeping raw tool output.
- A small OpenCode plugin could inject the notes file into the compaction summary, but the V2 compaction docs do not document such a hook; verify in source before building.

### Gaps
- No controlled study found that measures note files improving correctness after compaction; evidence is vendor experience (Anthropic, Manus).
- Did not verify basic-memory / server-memory feature details beyond repo metadata.
- Whether V2.0.29 resolves `instructions` entries is contradicted between sources; test with a sentinel file.

## Spec-first: write the exact external request shape, then test the outgoing body before implementing

### Takeaway
Research shows LLMs invent endpoints and arguments for rarely-seen APIs and that documentation retrieval helps exactly that case; there is no paper on spec-first files for agents, but the pattern follows directly: pin the request shape in a file, then write a test that asserts the outgoing request against it before writing the client.

### Cited Findings
- CloudAPIBench (Amazon, arXiv 2407.09726, 2024-07-13, ICSE-SEIP 2025): GPT-4o valid low-frequency API invocations 38.58%; documentation-augmented generation raises it to 47.94%; with sub-optimal retrieval, high-frequency API accuracy drops 39.02% absolute; selective retrieval (trigger only for unfamiliar APIs, via API index or model confidence) yields +8.20% absolute overall - [arXiv 2407.09726](https://arxiv.org/abs/2407.09726)
- WAPIIBench (arXiv 2509.20172, 2025-09-24): checks generated web API calls (method, URL, body, headers, query) against the API spec; "None of the evaluated open-source models was able to solve more than 40% of the tasks"; models hallucinate endpoints and misuse arguments - [arXiv 2509.20172](https://arxiv.org/abs/2509.20172), [HTML v2](https://arxiv.org/html/2509.20172v2)
- Tool-agent stability study covers incomplete tool documentation and parameter hallucination on ToolBench - [arXiv 2506.21967](https://arxiv.org/pdf/2506.21967v1)

### Inferences
- The observed bug (`legal_documents`, `business_name` instead of `end_business_id`, `business_documents[]`) is the low-frequency-API hallucination CloudAPIBench measures; Meta partner verification is about as low-frequency as it gets.
- Suggested sequence for the agent: (1) fetch the `.md`, (2) write `docs/external/meta-self-certify.md` with endpoint, method, Graph version, content type (multipart), and exact field names copied from the curl block plus the source URL, (3) write a test that intercepts the HTTP client (e.g. respx for httpx, nock/msw for Node, httptest for Go) and asserts method, path and the exact multipart field names from that file, (4) implement until it passes. The test survives compaction and fails loudly if names drift, fitting MIMIR's "acceptance first" builder.
- Because CloudAPIBench shows retrieval can hurt familiar APIs, gate the doc step on "external API not already used in this repo" rather than on every call.

### Gaps
- No empirical study found specifically on agents writing a request-shape file plus request-body tests before implementation; the recommendation is inferred.
- Interceptor library docs (respx, nock, msw) were not fetched in this run.
