# Subagent and multi-agent strategies for coding agents: when they help, when they hurt

Scope note: researched 2026-12-01. Dates are given per source. Anything from 2024 or early 2025 is marked as older. Vendor numbers are flagged as vendor-reported unless independently replicated. No source found measures subagents on a slow local model directly; the local-model sections combine anecdotal practitioner reports with arithmetic inference, and say so.

## 1. Patterns, and how the major coding agents implement them

### Takeaway
Every major coding agent now ships subagents. All of them steer toward the same narrow shape: read-only explorer subagents that run in a fresh context and return a summary. Writes stay with one main agent. Parallel writers are discouraged in the docs of Codex, Claude Code and Cognition alike.

### Cited Findings

**Pattern catalogue (as named in the sources)**
- Orchestrator-workers: a lead agent breaks the task down, spawns 3-5 subagents in parallel, and synthesizes their results. Subagents each run 3+ tools in parallel. This is the pattern behind Anthropic's Research feature (lead Claude Opus 4, Sonnet 4 subagents). Published June 13, 2025 - [Anthropic, multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system)
- Subagent as context firewall: "each sub-agent may use tens of thousands of tokens exploring" but returns a condensed summary, "often 1,000-2,000 tokens". The lead agent keeps only the synthesis. Sept 29, 2025 - [Anthropic, Effective context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
- The same article sets subagents beside two alternatives, each with its own fit. Compaction suits conversational back-and-forth. Structured note-taking (persistent memory outside the context) suits iterative development with milestones. Multi-agent suits complex research where parallel exploration pays off - [Anthropic, Effective context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
- Workflows vs agents, orchestrator-workers and evaluator-optimizer (a generator paired with a critic in a loop). Its general advice is to start with the simplest solution and add complexity only when it demonstrably helps. Dec 2024, older; not re-fetched this session - [Anthropic, Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
- Single-threaded linear agent plus context compression. This is Cognition's 2025 recommendation: "share full agent traces, not just individual messages", and "actions carry implicit decisions". For long tasks, a separate compression model condenses history into key details, events and decisions. Cognition calls that "hard to get right" and has fine-tuned smaller models for it. June 12, 2025 - [Cognition, Don't Build Multi-Agents](https://cognition.com/blog/dont-build-multi-agents)
- Reviewer with clean context, "smart friend" escalation, and manager-child "map-reduce-and-manage" delegation. These are the patterns Cognition reports as working in production as of April 22, 2026 - [Cognition, Multi-Agents: What's Actually Working](https://cognition.com/blog/multi-agents-working)
- Planner/executor and role-specialist pipelines from the research literature:
  - MapCoder: retrieval, planning, coding and debugging agents - [MapCoder-Lite paper](https://arxiv.org/html/2509.17489v2)
  - CodeR and MASAI: multi-agent issue resolution, both about 28.33% on SWE-bench Lite in mid-2024. That is older and long since superseded - [CodeR](https://arxiv.org/html/2406.01304v3); [MASAI](https://arxiv.org/html/2406.11638v1)

**Claude Code** ([docs](https://code.claude.com/docs/en/sub-agents), fetched 2026-12-01)
- Each subagent has its own context window, system prompt, tool allowlist or denylist, permissions, and an optional model (`sonnet`/`opus`/`haiku`/`inherit`/full ID). Definitions are Markdown files with frontmatter in `.claude/agents/` or `~/.claude/agents/`.
- Built-in subagents:
  - Explore: read-only code search, with quick, medium or very thorough levels.
  - Plan: read-only research used in plan mode.
  - general-purpose: all tools.
  - Helpers on Haiku or Sonnet, for example web-fetch and claude-code-guide.
- Nesting defaults to 3 layers (`CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH`; set it to 1 to disable). Up to 20 concurrent subagents per session (`CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`). Subagents can run in the background.
- Costs the docs state themselves:
  - A non-fork subagent "doesn't see your conversation history", so the delegation message must carry the context, "This can add latency while it gathers context".
  - Each subagent's requests count toward usage limits.
  - Many detailed reports returned at once can still fill the main context.
  - When combined subagent descriptions exceed about 15,000 tokens, Claude Code shows a startup warning.
  - Explore and Plan skip CLAUDE.md.
- The docs advise staying in the main conversation for:
  - frequent back-and-forth
  - phases that share significant context (plan, implement, test)
  - quick targeted changes
  - cases where latency matters
- They advise using a subagent for verbose output, enforced tool restrictions, or self-contained work that returns a summary.
- Cognition (June 2025) describes Claude Code's design as deliberately simple: subagents "don't work in parallel" with the main agent and usually answer questions rather than write code - [Cognition 2025](https://cognition.com/blog/dont-build-multi-agents). That description predates the background and concurrent subagents now in the docs.

**OpenAI Codex** ([subagents docs](https://learn.chatgpt.com/docs/agent-configuration/subagents), redirected from developers.openai.com, fetched 2026-12-01)
- Status:
  - Subagent workflows are "enabled by default" in current releases. `agents.enabled=false` turns them off.
  - An older Codex "multi-agent" page still calls the feature experimental, behind `/experimental` or a `multi_agent` flag. The two OpenAI pages conflict - [Codex multi-agent page](https://developers.openai.com/codex/multi-agent)
- Codex generally does not spawn subagents on its own. Local Codex spawns them on a direct request, or when AGENTS.md or skill instructions call for delegation.
- Built-in agent types:
  - `default`
  - `worker`: implementation and fixes
  - `explorer`: read-heavy codebase exploration
- Custom agents are TOML files in `.codex/agents/`.
- Concurrency is capped by `agents.max_concurrent_threads_per_session`, with no documented default; `agents.max_threads` is a legacy alias. A third-party SDK doc claims a default of 6. That is unverified - [hexdocs codex_sdk](https://hexdocs.pm/codex_sdk/10-subagents.md)
- The docs explicitly say subagent workflows "use more tokens than comparable single-agent runs".
- The docs frame the benefit as avoiding two problems:
  - context pollution: logs and stack traces burying useful information
  - context rot: decline as the main chat fills
- Recommended for:
  - read-heavy independent work: exploration, tests, triage, summarization
  - splitting very large inputs
- Cautioned against:
  - parallel write-heavy workflows, which bring conflicts and coordination overhead
  - work that isn't independent
  - non-interactive runs, where approvals fail

**OpenCode** ([agents docs](https://opencode.ai/docs/agents/), fetched 2026-12-01)
- Agent modes are `primary`, `subagent` or `all`. Agents are defined in Markdown under `.opencode/agents/` or in JSONC.
- Built-in agents:
  - primary: `build` (default coder), `plan` (no edits)
  - subagents: `general` (broad tools, cannot launch further subagents), `explore` (read-only code and web search)
  - hidden: `compaction`, `title`, `summary`
- Subagents "run with fresh context in their own child sessions" and always run in the background. The parent gets a report when a child goes idle.
- The current docs name the launching mechanism the `subagent` tool and permission action. Older OpenCode versions called it the "task" tool; the docs page no longer uses that name.
- Each agent can set its own model as `provider/model#variant`, so a different (smaller or local) model per subagent is first-class. The docs do not discuss cost or local models.

**Devin / Cognition**
- Production Devin uses read-only subagents, a clean-context reviewer (Devin Review), smart-friend escalation and manager-child delegation - [Cognition 2026](https://cognition.com/blog/multi-agents-working)
- Devin CLI docs warn that each nesting level spawns more agents with their own context windows and inference calls. Seen only in a search snippet, not fetched - [Devin CLI subagents](https://docs.devin.ai/cli/subagents.md)

### Inferences
- The industry has converged on "subagent = a tool call that happens to be an LLM". It is read-only, starts in a fresh context, and returns a short summary. Cognition says so directly: read-only subagents "mostly resemble tool calls rather than true multi-agent collaboration".
- Multi-writer swarms are the pattern nobody ships as a default.
- Per-agent model selection exists in Claude Code, Codex and OpenCode. A local setup can mechanically point explorers at a smaller or faster model than the main agent. Whether that helps is a separate question (see section 4).

### Gaps
- Cursor's (background agents, parallel agents) and OpenHands' (delegation / AgentDelegate, microagents) current subagent implementations were not researched in this pass. No primary source was fetched for either.
- No primary-source default for Codex's thread cap.

## 2. Published evidence for and against

### Takeaway
The strongest positive number, Anthropic's +90.2%, comes from breadth-first web research, not coding, and costs about 15x the tokens of chat. The best controlled study, Google/MIT 2025 (180 configurations, including SWE-bench Verified and Terminal-Bench), found that multi-agent variants slightly degraded SWE-bench Verified performance (-2% to -15%) at 58-515% overhead. Failure-taxonomy work (MAST) finds that most multi-agent failures come from system design and verification, not model weakness.

### Cited Findings

**For (mostly on research tasks, not coding)**
- Multi-agent (Opus 4 lead + Sonnet 4 subagents) beat single-agent Opus 4 by 90.2% on Anthropic's internal research eval. Vendor-reported, internal eval, not replicated - [Anthropic, June 2025](https://www.anthropic.com/engineering/multi-agent-research-system)
- What drove the variance on BrowseComp:
  - Three factors explained 95% of performance variance, and token usage alone explained 80%. The others were tool-call count and model choice.
  - Upgrading to Sonnet 4 gained more than doubling the token budget on Sonnet 3.7.
  - Multi-agent works largely because it spends more tokens in parallel contexts.
  - [Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)
- Parallel subagents plus parallel tool calls "cut research time by up to 90% for complex queries". Vendor-reported - [Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)
- Devin Review (a clean-context reviewer agent) catches "an average of 2 bugs per PR, of which roughly 58% are severe". Vendor-reported; no control baseline given - [Cognition, Apr 2026](https://cognition.com/blog/multi-agents-working)
- Google/MIT: centralized multi-agent gained +80.8% on Finance-Agent, a decomposable financial-analysis task - [Kim et al., arXiv 2512.08296](https://arxiv.org/html/2512.08296)
- CodeR and MASAI each set the SWE-bench Lite state of the art at 28.33% in mid-2024 with multi-agent or modular designs. Older; this was the pre-frontier-agent era - [CodeR](https://arxiv.org/html/2406.01304v3); [MASAI](https://arxiv.org/html/2406.11638v1)

**Against / mixed**
- Google/MIT, "Towards a Science of Scaling Agent Systems" (Dec 2025):
  - Setup: 180 configurations, models GPT-5 nano/mini/full, Gemini 2.0 Flash / 2.5 Flash / 2.5 Pro, Claude Sonnet 3.7/4/4.5.
  - Results by benchmark:
    - SWE-bench Verified: every multi-agent variant slightly degraded performance (about -2% to -15%).
    - Terminal-Bench: mixed (Independent +1.7%, Centralized -19.2%).
    - PlanCraft (sequential planning): -39% to -70% for every variant.
    - Average multi-agent effect across benchmarks: about -0.3%, with high variance.
  - Token/turn overhead vs single agent: Independent +58%, Centralized +285%, Decentralized +263%, Hybrid +515%. Success per turn fell from 0.466 for a single agent to 0.074 for Hybrid.
  - "Capability saturation": once single-agent accuracy is above about 45%, adding agents gives negative returns (β = -0.236, p = 0.004).
  - Tool-coordination penalty grows with tool count (β = -0.096, p = 0.002).
  - Error amplification vs single agent: Independent 17.2x, Decentralized 7.8x, Hybrid 5.1x, Centralized 4.4x. The paper notes these terms were not significant in the full model.
  - Conclusion: "architecture-task alignment, not number of agents, determines collaborative success."
  - Single research group, not independently replicated; v1 and v3 numbers differ slightly.
  - [arXiv 2512.08296](https://arxiv.org/html/2512.08296); [Google Research blog](https://research.google/blog/towards-a-science-of-scaling-agent-systems-when-and-why-agent-systems-work/)
- MAST, "Why Do Multi-Agent LLM Systems Fail?" (Cemri et al., UC Berkeley; NeurIPS 2025 D&B):
  - Data: 1,642 annotated traces from 7 frameworks (MetaGPT, ChatDev, HyperAgent, AppWorld, AG2, Magentic-One, OpenManus), κ = 0.88. Failure rates range from 41% to 86.7%.
  - 14 failure modes in 3 categories (percentages summed per mode by me, not stated by the paper):

    | Category | Share | Largest modes |
    |---|---|---|
    | System design | ~44% | step repetition 15.7%, unaware of termination 12.4%, disobey task spec 11.8% |
    | Inter-agent misalignment | ~32% | reasoning-action mismatch 13.2%, task derailment 7.4%, fail to ask for clarification 6.8% |
    | Task verification | ~23.5% | incorrect verification 9.1%, no or incomplete verification 8.2%, premature termination 6.2% |

  - ChatDev scores 33.3% correct on ProgramDev. Interventions helped only partly: role clarification +9.4%, a top-level verification step +15.6%.
  - The authors: "MAS failure is not merely a function of challenges in the underlying model."
  - [arXiv 2503.13657v3](https://arxiv.org/html/2503.13657v3); [Berkeley MAST project](https://sky.cs.berkeley.edu/project/mast/)
- Cognition's Flappy Bird example:
  - Two parallel subagents produce a Mario-style background and a bird that doesn't move like Flappy Bird, and the final agent can't reconcile them.
  - Passing the original task to both does not fix it, because tool calls and multi-turn decisions shape interpretation.
  - The 2025 edit-apply split (big model describes, small model applies) was "often faulty". The field has moved to one model deciding and editing in a single action.
  - [Cognition 2025](https://cognition.com/blog/dont-build-multi-agents)
- Cognition's April 2026 update: "Our original observations still hold today for parallel-writer swarms", and "multi-agent systems work best today when writes stay single-threaded". Unstructured swarms are "mostly a distraction" - [Cognition 2026](https://cognition.com/blog/multi-agents-working)
- Anthropic itself: "most coding tasks involve fewer truly parallelizable tasks than research", and agents are "not yet great at" real-time coordination and delegation - [Anthropic, June 2025](https://www.anthropic.com/engineering/multi-agent-research-system)
- Simple single agents are near the top on coding benchmarks:
  - mini-SWE-agent, an agent class of about 100 lines with only bash and a ReAct loop, self-reports ">74%" on SWE-bench Verified with Gemini 3 Pro. Self-reported - [mini-swe-agent GitHub](https://github.com/SWE-agent/mini-swe-agent); [PyPI](https://pypi.org/project/mini-swe-agent/)
  - It is the harness for the official SWE-bench "Bash Only" leaderboard - [swebench.com/bash-only](https://www.swebench.com/bash-only.html)
  - One user issue reported 1/10 resolved on another model, so results are configuration-sensitive - [mini-swe-agent issue #798](https://github.com/SWE-agent/mini-swe-agent/issues/798)

### Inferences
- On coding specifically, no controlled evidence shows multi-agent beating a well-built single agent on SWE-bench-style tasks with a frontier model. The one controlled study that included SWE-bench Verified found small degradations. Positive coding results are either vendor-reported (Devin Review), on narrow function-level benchmarks (MapCoder on HumanEval), or from 2024 when single-agent scaffolds were weak (CodeR, MASAI).
- Anthropic's "token usage explains 80% of variance" cuts both ways. Subagents help because they spend more tokens without crowding one context. When tokens are the scarce resource, which is the local-model case, that same mechanism becomes a cost.

### Gaps
- No Terminal-Bench 2.0 leaderboard write-up was found that cleanly compares a multi-agent and a single-agent scaffold on the same model.
- No numbers retrieved for MetaGPT, ChatDev (besides MAST's), AgentCoder or HyperAgent on SWE-bench.
- No independent replication of Anthropic's +90.2%.

## 3. When subagents help vs hurt, and what they cost

### Takeaway
They help for breadth-first, read-only, independent work: code search across many files, doc lookups, log triage, review with a fresh context. They also help in keeping the main context small. They hurt for sequential, tightly coupled work: implementing a change, multi-step debugging, anything that needs shared implicit decisions. In those cases they also multiply tokens 1.6-15x, and errors compound.

### Cited Findings
- Help conditions:
  - Anthropic: "heavy parallelization, information that exceeds single context windows, and interfacing with numerous complex tools". Effort scaling: simple fact-finding gets 1 agent and 3-10 tool calls; comparisons get 2-4 subagents; complex research gets 10+.
  - Codex: read-heavy independent work and splitting very large inputs.
  - Claude Code: verbose output, self-contained work with a summarizable result.
  - [Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system); [Codex docs](https://learn.chatgpt.com/docs/agent-configuration/subagents); [Claude Code docs](https://code.claude.com/docs/en/sub-agents)
- Hurt conditions:
  - Anthropic: "domains that require all agents to share the same context or involve many dependencies between agents".
  - Codex: parallel write-heavy workflows and non-independent work.
  - Claude Code: iterative refinement, shared-context phases, latency-sensitive work.
  - Google/MIT: sequential tasks and baselines above about 45%.
  - [Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system); [Codex docs](https://learn.chatgpt.com/docs/agent-configuration/subagents); [Claude Code docs](https://code.claude.com/docs/en/sub-agents); [Kim et al.](https://arxiv.org/html/2512.08296)
- Token cost:
  - Agents use about 4x the tokens of chat; multi-agent about 15x - [Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)
  - Turn and token overhead of +58% to +515% vs single agent - [Kim et al.](https://arxiv.org/html/2512.08296)
  - Codex docs confirm more tokens than single-agent - [Codex docs](https://learn.chatgpt.com/docs/agent-configuration/subagents)
- Observed failure modes when subagents are poorly briefed:
  - spawning 50 subagents for simple queries
  - endless searching for nonexistent sources
  - subagents distracting each other with updates
  - duplicated work (two subagents researching the same 2025 supply-chain topic)
  - The fix was explicit delegation briefs: objective, output format, tool and source guidance, task boundaries - [Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)
- Reviewer subagents need a "communication bridge" to filter findings and avoid loops between reviewer and coder - [Cognition 2026](https://cognition.com/blog/multi-agents-working)
- Verification is the biggest lever against multi-agent failure:
  - MAST: adding a top-level verification step gave the largest intervention gain (+15.6%) - [MAST](https://arxiv.org/html/2503.13657v3)
  - Google/MIT: centralized architectures, where an orchestrator validates subagent output, had the lowest error amplification (4.4x vs 17.2x for independent) - [Kim et al.](https://arxiv.org/html/2512.08296)
- Synchronous subagent execution "creates bottlenecks", since the lead waits for the slowest subagent - [Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)

### Inferences
- A decision rule consistent with all sources:
  - Spawn a subagent only when the work is read-only, independent, and produces more raw tokens than its summary (roughly 10x or more).
  - Keep planning, editing and debugging in one thread.
  - Use the orchestrator, or deterministic checks such as tests and linters, to verify subagent claims rather than trusting them.
- A clean-context reviewer is the one write-adjacent pattern with production support. It is sequential (after the edit), not parallel, so it does not suffer from conflicting implicit decisions.

### Gaps
- No published ablation was found that isolates "context firewall" value: the same model and task, an explorer subagent vs inline search followed by compaction. Claude Code and Codex assert the benefit but publish no numbers.

## 4. Small or local models: what practitioners and papers say, and the arithmetic for a ~27B model at ~150-250 tok/s prefill

### Takeaway
The evidence is thin and mostly anecdotal, but it points one way. Small models are worse orchestrators and worse subagents: format errors, tool misuse, poor synthesis. Every subagent pays a full prefill of its system prompt, tool schemas and injected context, which on slow local hardware costs minutes. Cognition, with frontier resources, reports that a weaker primary model with a smart-friend escalation "was not good enough". For a slow local 27B, read-only explorers are worth it only when they replace much more main-context reading than they cost, they run serially, and their prompts are tiny and cache-friendly. Deterministic tools (grep, tree-sitter maps, scripted checks) usually beat LLM subagents here.

### Cited Findings
- Small models in multi-agent pipelines break on protocol:
  - MapCoder's four-agent pipeline (retrieval, plan, code, debug) run on Qwen2.5-7B without fine-tuning hit XML format failures: 29 on xCodeEval, 30 on APPS, 59 on CodeContests.
  - On xCodeEval it scored 13.21%, below direct single-prompt prompting at 18.87%.
  - Distilling the pipeline into one 7B with per-role LoRA adapters (MapCoder-Lite) fixed the format failures and raised xCodeEval to 28.30%. That is close to Qwen2.5-32B in the same pipeline (33.02%) at about 4x less memory (15.6 vs 65.6 GB) and about 3.7x lower time per output token.
  - [MapCoder-Lite, arXiv 2509.17489](https://arxiv.org/html/2509.17489v2)
- Weak primary plus strong helper does not rescue the weak primary:
  - SWE-1.5 (950 tok/s) as primary with a frontier smart-friend was "not good enough". The author calls it "an open problem" and likely a training issue.
  - Even so, the successor SWE 1.6 reportedly reaches "Opus-4.5 level performance on SWE-bench".
  - Vendor-reported - [Cognition 2026](https://cognition.com/blog/multi-agents-working)
- Google/MIT found capability has a linear positive effect, with no sign that weaker models gain more from multi-agent. Coordination gains shrink as the single-agent baseline rises, and turn overhead stays at +58-515% regardless - [Kim et al.](https://arxiv.org/html/2512.08296)
- Practitioner field report (anecdotal, one setup: Opus main agent delegating to local Ollama 7-30B subagents on a 36 GB M3 Pro, March 2026) - [Xaden, DEV](https://dev.to/xadenai/the-local-ai-delegation-problem-why-small-models-fail-and-how-to-fix-it-36ae)
  - Delays observed:
    - Injected workspace context added "~100 seconds of processing per subagent".
    - Cold model reloads took 60-90 s.
    - Qwen3 thinking mode added about 21 s per response.
  - Failures observed:
    - Small models called web_search for trivia.
    - Four deep research tasks on 7-8B models ran 36 minutes with no useful output.
    - One subagent overwrote AGENTS.md.
  - Recommendations:
    - task prompts under 500 tokens for 7-8B models
    - read files by path, not pasted
    - turn thinking off for simple tasks
    - hard per-spawn timeouts (60-120 s for lookups, never more than 5 min locally)
    - deny unneeded tools
    - forbid writes outside a scope
- llama.cpp serving notes (anecdotal / forum-level):
  - Parallel slots split the KV cache and context budget, so a single-user agent is advised to start with `--parallel 1`.
  - Parallel subagent requests queue behind each other.
  - Prefill, not generation, dominates agent latency: one report saw about 8.5 s to process a ~14.5k-token agent prompt.
  - Changing anything early in the prompt invalidates the prompt cache.
  - [HF forum](https://discuss.huggingface.co/t/what-should-i-change-to-optimize-local-hosted-ai/176339); [Hannecke, Tuning llama-server on Apple Silicon](https://medium.com/@michael.hannecke/tuning-llama-server-on-apple-silicon-9b3e778ab100); [Silex engine write-up](https://contra.com/p/UWUb2qNo-local-first-ai-agent-inference-optimization-silex-engine)
- A zerostack design write-up suggests cheaper, faster models for exploration subagents and the heavy model for main coding. Opinion - [zerostack subagents design](https://dev.to/gi-dellav/subagents-design-zerostack-16e7)
- Cognition's 2025 finding: small "apply" models misread slight ambiguities and made wrong edits. Do not hand writes to a weaker model - [Cognition 2025](https://cognition.com/blog/dont-build-multi-agents)

### Inferences (arithmetic and reasoning, not measured by any source)
- Prefill cost per subagent at 150-250 tok/s:
  - A subagent that starts with a 10k-token system prompt plus tool schemas spends about 40-67 s reading before its first action.
  - If it then reads 30k tokens of files, add 2-3.3 min, plus generation.
  - A 4-subagent fan-out on one slot serializes to roughly 4x that, often 8-15+ min. The main agent's own prefix cache stays intact, but nothing is gained in wall-clock time.
  - The +58-515% turn overhead from Google/MIT therefore translates almost directly into wall-clock time locally, where on cloud APIs parallelism would hide it.
- Parallelism buys nothing with one slot. With N slots, llama.cpp splits KV and context budget, so each subagent gets a smaller window, and prefill throughput is shared on the same GPU.
  - The latency benefit Anthropic reports (up to -90% research time) depends on truly parallel inference capacity, which a single local server lacks.
- The context-firewall benefit still holds locally, and matters more:
  - A context-limited 27B degrades faster with context rot.
  - Keeping raw exploration out of the main thread, while getting a 1-2k-token summary back, can be net positive even when run serially.
  - It pays only when raw-read tokens are much larger than the subagent's fixed prompt plus summary, and when the summary is trustworthy. MapCoder-Lite and MAST suggest small models often produce malformed or unverified summaries.
- Prefix-cache-friendly design matters more than agent count:
  - Every distinct subagent system prompt is a cache miss.
  - A single fixed subagent prompt, with the variable brief at the end, lets repeated explorer spawns reuse a cached prefix.
  - The 14.5k-token / 8.5 s and cache-invalidation reports support this. The specific benefit for subagents is inferred.
- Replacing LLM subagents with deterministic tools fits these constraints best:
  - repo maps, grep, tree-sitter symbol indexes, test runners that return compact structured results
  - These give the context-firewall effect at zero prefill cost and avoid the MAST verification failures.
  - Cognition: read-only subagents "mostly resemble tool calls"; Anthropic: token budget drives results.
- A clean-context reviewer pass (sequential, after the edit) is the one LLM-subagent pattern most likely to pay off locally. It reads only the diff and the relevant files, its input is small, and it targets the verification failures that dominate MAST. No local-model measurement of this was found.

### Gaps
- No published benchmark measures subagent vs single-agent on a local 20-35B model under prefill-bound conditions (100-300 tok/s, 1-4 slots). Every local claim above is anecdotal or inferred.
- No source quantifies how summary quality from a small explorer subagent degrades vs a frontier one. Nor does any source give the main-agent accuracy cost of a wrong or malformed summary.
- I did not find OpenCode or Codex guidance specific to local models with subagents.
