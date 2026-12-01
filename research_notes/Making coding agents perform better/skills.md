# Skills for coding agents: the Agent Skills standard (SKILL.md) and its effect on agent performance

Research date: 2026-12-01. Dates are given on every source so older material can be weighed. "Vendor claim" marks numbers that no independent party has reproduced.

## 1. What the Agent Skills format is, who defined it, and how each agent discovers, selects and loads skills

### Takeaway
A skill is a folder with a `SKILL.md` file: YAML frontmatter (`name`, `description`) plus Markdown instructions, with optional `scripts/`, `references/` and `assets/`. Anthropic shipped it for Claude in October 2025 and published it as an open standard (agentskills.io) in December 2025. Claude Code, Codex, OpenCode, Pi, Gemini CLI and many other agents now load it the same way: name and description are always in context, the body is read only when needed, and bundled files are read only when the body points to them. The agents differ in how the body gets loaded: a dedicated tool (OpenCode `skill`, Gemini `activate_skill`, Claude Code `Skill`), or the model reading the file with its normal read tool (Pi, Codex).

### Cited Findings
**Origin and spec**
- Anthropic introduced skills on 2025-10-16 as "organized folders of instructions, scripts, and resources that agents can discover and load dynamically". A 2025-12-18 update says they were released as an open standard. - [Anthropic Engineering, "Equipping agents for the real world with Agent Skills"](https://www.anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills)
- Spec fields: `name` (required, 1-64 chars, lowercase a-z/0-9/hyphens, no leading, trailing or double hyphen, must match the parent directory); `description` (required, 1-1024 chars, "what the skill does and when to use it"); optional `license`, `compatibility` (max 500 chars), `metadata` (string map) and `allowed-tools` (space-separated, marked experimental). The body has "no format restrictions". Optional dirs are `scripts/`, `references/` and `assets/`. The validator is `skills-ref validate ./my-skill`. - [agentskills.io specification](https://agentskills.io/specification)
- The spec states three disclosure levels: metadata about 100 tokens per skill, loaded at startup for all skills; instructions under 5,000 tokens recommended, loaded on activation; resources loaded only when needed. It also says to keep `SKILL.md` under 500 lines and file references one level deep. - [agentskills.io specification](https://agentskills.io/specification)
- Secondary sources say the standard lives at github.com/agentskills/agentskills (code Apache-2.0, docs CC-BY-4.0). Reported adopter counts are 26+, 32 (March 2026) and 44 clients (mid-2026). Two secondary sources say Anthropic donated the standard to the Linux Foundation's Agentic AI Foundation on 2026-10-22; **I could not confirm this from a primary source**. - [env.dev](https://env.dev/ai/agent-skills), [paperclipped.de](https://www.paperclipped.de/en/blog/agent-skills-open-standard-interoperability/), [agentscamp.com](https://agentscamp.com/guides/skills/agent-skills-open-standard)
- Simon Willison (2025-10-16): skills "aren't tied to Claude". He notes that Codex CLI or Gemini CLI can be pointed at a skills folder and use it even without built-in support, because skills only need a filesystem and the ability to read files and run commands. - [Simon Willison](https://simonwillison.net/2025/Oct/16/claude-skills/)

**Claude Code** (docs as of 2026-12)
- Locations: enterprise managed, `~/.claude/skills/<name>/SKILL.md`, project `.claude/skills/` (from the start directory up to the repo root), nested `<subdir>/.claude/skills/` (loaded the first time Claude touches a file in that subdir), and plugin `skills/`. Enterprise beats personal, and personal beats project. - [Claude Code docs: Skills](https://code.claude.com/docs/en/skills)
- Frontmatter extends the spec with `when_to_use`, `argument-hint`, `arguments`, `disable-model-invocation`, `user-invocable`, `allowed-tools`/`disallowed-tools`, `context: fork` (runs the skill in a subagent), `agent`, `model`, `effort`, `hooks` and `paths` (path-scoped activation). - [Claude Code docs: Skills](https://code.claude.com/docs/en/skills)
- Custom slash commands have been merged into skills: `.claude/commands/*.md` still works, and a skill wins a name clash. `disable-model-invocation: true` removes the description from context, so the skill can only be run with `/name`. - [Claude Code docs: Skills](https://code.claude.com/docs/en/skills)
- Skill content is added once on invocation and "doesn't re-read the file". After compaction Claude Code "can keep only the start of an invoked skill", so the most important instructions should go first. - [Claude Code docs: Skills](https://code.claude.com/docs/en/skills)

**OpenAI Codex** (docs as of 2026-12; the old developers.openai.com/codex/skills URL now redirects to learn.chatgpt.com)
- Locations: `.agents/skills` in each directory from the CWD up to the repo root, `$HOME/.agents/skills`, `/etc/codex/skills`, and bundled system skills (`skill-creator`, `skill-installer`). `name` and `description` are required. An optional `agents/openai.yaml` sets UI fields, `policy.allow_implicit_invocation` (default true) and `dependencies.tools` (e.g. MCP servers). - [Codex: Build skills](https://learn.chatgpt.com/docs/build-skills)
- Explicit invocation is `$skill` or `/skills` in the CLI and `@` in ChatGPT. Implicit invocation happens when the task matches the description. The initial list holds name, description and file path; the full `SKILL.md` loads on selection. - [Codex: Build skills](https://learn.chatgpt.com/docs/build-skills)

**OpenCode** (docs as of 2026-12)
- Global locations: `~/.config/opencode/skills`, plus compatibility paths `~/.claude/skills` and `~/.agents/skills`. Project locations: `.opencode/skills`, `.claude/skills` and `.agents/skills`, searched from the CWD up to the filesystem root. A `skills` array in `opencode.json` accepts paths or http(s) catalogs. Search stops 6 directories deep. - [OpenCode docs: Skills](https://opencode.ai/docs/skills/)
- "All frontmatter is optional at runtime". Skills with no `description` are not advertised. The V2 runtime does not enforce the 64-char name, the name/dir match, or a maximum description length. - [OpenCode docs: Skills](https://opencode.ai/docs/skills/)
- At each model step OpenCode lists permitted skills as "only the ID, name, and description". The model calls the `skill` tool with `{"id": ...}`, and OpenCode then adds the body (frontmatter stripped), the base directory and up to 10 supporting file paths. Users can force a load with `@skill-id`. Permissions (`allow`/`ask`/`deny`, last match wins) can be scoped per agent. `disable-model-invocation: true` or `metadata.opencode/autoinvoke: false` hides a skill from the model but keeps it loadable by explicit ID. - [OpenCode docs: Skills](https://opencode.ai/docs/skills/)

**Pi coding agent** (badlogic/pi-mono, docs fetched 2026-12)
- Pi "implements the Agent Skills specification". At startup it adds each skill's name, description and path to the system prompt, and when a task matches, the model reads `SKILL.md` itself. The docs say: "A model might fail to load a relevant skill, so use `/skill:name` when you need to force it." Pi also reads `~/.agents/skills/` and `.agents/skills/`. Skills without a description are not loaded, and on a name collision the first discovered skill wins. - [pi-mono docs/skills.md](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/skills.md)

**Gemini CLI**
- The model calls an `activate_skill(name)` tool, whose `name` is an enum, when a task matches a description. Users cannot call the tool directly. By default, each activation asks the user for permission. - [Gemini CLI docs: activate_skill](https://geminicli.com/docs/tools/activate-skill), [Gemini CLI docs: Agent Skills](https://geminicli.com/docs/cli/skills/)

**Others**
- obra/superpowers lists install paths for 16 harnesses: Claude Code, Antigravity, Codex App/CLI, Cursor, Devin CLI, Factory Droid, Gemini CLI, GitHub Copilot CLI, Grok Build CLI, Kimi Code, OpenCode, Pi, Qwen Code, Hermes Agent and Muse. This is indirect evidence that these harnesses load the format. - [obra/superpowers](https://github.com/obra/superpowers)
- Secondary sources list JetBrains Junie, Sourcegraph Amp, Block Goose, GitHub Copilot, VS Code and Cursor as adopters. I did not check these against each vendor's own docs. - [paperclipped.de](https://www.paperclipped.de/en/blog/agent-skills-open-standard-interoperability/)

### Inferences
- OpenCode's mechanism (a `skill` tool, a list re-sent each step, `@skill-id` force-load, a per-agent `deny`) is the one that matters for the 27B setup. Forcing a load with `@skill-id` or a slash command skips the model's selection step entirely, and selection is the weak point for small models (see section 3).
- OpenCode reads `.claude/skills` and `.agents/skills`, so one skill tree can serve Claude Code, Codex, Pi and OpenCode. `.agents/skills/` is the most portable location.

### Gaps
- I did not fetch Cursor's skills docs, so its loading mechanism is unconfirmed.
- I could not confirm the governance transfer to the Agentic AI Foundation from a primary source.

## 2. Token cost of skills in context, how progressive disclosure keeps it down, and how to write descriptions that get picked

### Takeaway
Each installed skill costs roughly 30-100 tokens of always-on context (name plus description). The body (target under 5k tokens) is paid only on activation, and scripts cost only their output. Every major harness caps the listing, at 1-2% of the context window or a fixed number of characters, and drops or truncates descriptions when there are too many skills. Writing guidance is consistent across vendors: put "what it does + when to use it" first, use concrete trigger keywords, write in the third person, and test both should-trigger and should-not-trigger prompts.

### Cited Findings
- Spec: metadata is "~100 tokens" per skill and instructions are "< 5000 tokens recommended". - [agentskills.io specification](https://agentskills.io/specification)
- Willison: each skill costs "a few dozen extra tokens" at session start. He compares this with GitHub's MCP server, which "famously consumes tens of thousands of tokens of context". - [Simon Willison, 2025-10-16](https://simonwillison.net/2025/Oct/16/claude-skills/)
- Claude Code: the listing budget "scales at 1% of the model's context window". On overflow, it drops descriptions starting with the least-used skills (names always stay), and each entry's `description`+`when_to_use` is capped at 1,536 chars. Budget controls are `skillListingBudgetFraction`, `SLASH_COMMAND_TOOL_CHAR_BUDGET` and `skillListingMaxDescChars`, and low-priority skills can be set to `"name-only"` via `skillOverrides`. `/doctor` estimates the listing's cost, and `/skill-doctor` finds unused skills. - [Claude Code docs: Skills](https://code.claude.com/docs/en/skills)
- Codex: the initial list uses at most 2% of the context window, or 8,000 chars if the window is unknown. It "shortens skill descriptions first" and may omit skills. `skills.max_context_tokens` raises the cap to at most 10,000 tokens. - [Codex: Build skills](https://learn.chatgpt.com/docs/build-skills)
- OpenCode has no documented listing budget and does not enforce a description length limit. - [OpenCode docs: Skills](https://opencode.ai/docs/skills/)
- Bundled scripts "can be run through bash without loading their full contents into context. Only the script's output consumes tokens", and reference files cost nothing "until actually read". - [Anthropic: Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)
- Description guidance from Anthropic:
  - Write in the third person ("Processes Excel files...", not "I can help...") because the description "is injected into the system prompt".
  - Include both what the skill does and when to use it, with specific key terms.
  - Avoid "Helps with documents".
  - Claude chooses from "potentially 100+ available Skills".
  - Names should be gerunds (`processing-pdfs`), not vague (`helper`, `utils`).
  - [Anthropic: Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)
- Body guidance from Anthropic:
  - Keep the body under 500 lines, with references one level deep. Nested references make Claude preview with `head -100` and miss content.
  - Put a table of contents at the top of any reference file over 100 lines.
  - Give one default approach instead of many options.
  - Prefer scripts for deterministic steps.
  - Use plan-validate-execute loops with verbose validator errors.
  - Avoid time-sensitive text.
  - [Anthropic: Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)
- Anthropic says to test with every model you plan to use: "What works perfectly for Opus might need more detail for Haiku." It recommends evaluation-first development: run without the skill, record the failures, write three evals, then write minimal instructions. - [Anthropic: Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)
- Codex guidance: "Front-load the main use case and trigger words", "state when the skill should and should not trigger", and test prompts against the description. - [Codex: Build skills](https://learn.chatgpt.com/docs/build-skills)
- Claude Code's skill-creator plugin tunes descriptions by generating should-trigger and should-not-trigger prompts and measuring the hit rate. It also benchmarks pass rate, tokens and time with and without the skill. - [Claude Code docs: Skills](https://code.claude.com/docs/en/skills)

### Inferences
- Prefill cost on the 27B local model. At 150-250 tok/s with no cache, every 1,000 always-on tokens costs about 4-7 s.
  - A list of 20 skills at about 60 tokens each (about 1.2k tokens) is cheap, especially when it is a stable prefix that a KV/prefix cache can reuse.
  - Loading a 5k-token body costs about 20-33 s of prefill. It then sits in history for the rest of the session and has to be re-prefilled whenever the cache is invalidated.
  - For this setup, aim for SKILL.md bodies of 1-2k tokens and push the rest into scripts and references.
- OpenCode re-sends the list "at each model step", so the order and content of the list must stay byte-stable or it will break prefix caching. This is an inference from the docs; I have not measured it.

### Gaps
- I found no published measurement of the tokens one skill actually adds per harness, beyond the spec's "~100" and Willison's "few dozen".
- Appendix L of SkillsBench (token and cost overhead) was not in the part I read.

## 3. Evidence that skills raise success rates on coding and agent tasks, and whether small or open models benefit as much

### Takeaway
The best independent evidence (SkillsBench, 87 tasks, 18 configurations) shows curated skills raise average pass rate from 33.9% to 50.5%. The gain is smaller for software engineering (+11.6 pp) than for science domains. Self-generated skills hurt, and long or comprehensive skills and bundles of 4+ skills give much less. Two results contradict the optimism. Vercel found that skills the model must choose to load were not invoked in 56% of cases and added nothing by default. A web-development benchmark found that injected skills reduced pass rates by 1.3-4.2% while raising token cost 72-394%. On model size, a paper covering 270M-80B open models found very small models often fail to select the right skill, while 30B-80B models benefit substantially. A 27B model sits at the lower edge of that range.

### Cited Findings
**SkillsBench** (arXiv 2602.12670; v1 2026-02-13, v4 2026-06-14; Xiangyi Li + 76 others, Dawn Song last author; independent of any single vendor, though Anthropic, OpenAI and Google models were tested)
- v4 covers 87 tasks across 8 domains with deterministic verifiers and 18 model-harness configurations, each run with and without skills. Curated skills raise the average pass rate from **33.9% to 50.5% (+16.6 pp)**, and per-configuration gains range from +4.1 to +25.7 pp. - [arXiv 2602.12670v4 abstract](https://arxiv.org/abs/2602.12670v4)
- v1 described 86 tasks across 11 domains and 7 configurations, and other papers note the numbers are not comparable across versions. - [arXiv 2602.12670v1](https://arxiv.org/abs/2602.12670v1)
- Gain by domain:

  | Domain | Without skills | With skills | Gain |
  |---|---|---|---|
  | Software Engineering (16 tasks) | 37.6% | 49.2% | **+11.6 pp** |
  | Natural Science (largest) | 42.0% | 70.8% | +28.8 pp |
  | Media & Content Production | | | +24.1 pp |
  | Cybersecurity | | | +18.9 pp |
  | Mathematics & OR (smallest) | | | +9.7 pp |

  [SkillsBench v4 HTML](https://arxiv.org/html/2602.12670v4)
- **Self-generated skills fall below the no-skills baseline**: -8.1 pp (Claude Code + Opus 4.7), -11.3 pp (Codex + GPT-5.5) and -11.5 pp (Gemini CLI + Gemini 3.1 Pro). Curated skills add +18.2 to +24.8 pp on the same configurations. - [SkillsBench v4 HTML](https://arxiv.org/html/2602.12670v4)
- Number of skills: 1 skill +18.0 pp, 2-3 skills +19.0 pp, **4 or more +10.1 pp**. Complexity: compact +19.0, standard +21.5, detailed +14.5, **comprehensive +0.7 pp**. The abstract says "Focused Skills with at most three modules outperform larger or exhaustive bundles". - [SkillsBench v4 HTML](https://arxiv.org/html/2602.12670v4)
- 13 of 87 tasks got worse with skills, by up to -7.4 pp. - [SkillsBench v4 HTML](https://arxiv.org/html/2602.12670v4)
- Smaller models: MiniMax M2.7 with skills (34.9%) beat GLM 5.1 without skills (32.7%) and MiniMax M3 without skills (29.7%), all in OpenHands. The model list includes open models (GLM 5.1, Kimi K2.6, MiniMax, DeepSeek V4) but no 27B-class local model. - [SkillsBench v4 HTML](https://arxiv.org/html/2602.12670v4)
- Invocation: "Skill discovery is usually not the bottleneck", but a high invocation rate does not guarantee resolution, and some harnesses "acknowledge Skills content but proceed without invoking it". - [SkillsBench v4 HTML](https://arxiv.org/html/2602.12670v4)
- The harness matters as much as the skill. Opus 4.7 scores 61.2% in Claude Code but 53.1% in OpenHands, and Gemini 3.1 Pro scores 60.8% in Gemini CLI vs 52.8% in OpenHands. - [SkillsBench v4 HTML](https://arxiv.org/html/2602.12670v4)

**Vercel, "AGENTS.md outperforms skills in our agent evals"** (2026-01-27; vendor eval on Next.js 16 APIs absent from training data; model and eval count not stated; not independently reproduced)

| Condition | Pass rate | Gain over baseline |
|---|---|---|
| No docs (baseline) | 53% | |
| Skill, default behaviour | 53% | +0 |
| Skill with explicit instructions to use it | 79% | +26 pp |
| Compressed 8 KB docs index in AGENTS.md (down from about 40 KB) | **100%** | +47 pp |

- The skill was **not invoked in 56% of cases**.
- Vercel's explanation is that AGENTS.md has "no decision point", is always available, and avoids sequencing issues.

[Vercel blog](https://vercel.com/blog/agents-md-outperforms-skills-in-our-agent-evals)

**"Signal or Noise? A Benchmark Study of Agent Skills in Web Development"** (arXiv 2608.23067, 2026-08-24; independent)
- Setup: 4 models, 31 public WebDev skills, 50 Web-Bench projects and 1,000 tasks, with a length-matched irrelevant-skill control.
- Injecting the matched skill **lowered mean Pass@2 by 1.3-4.2%** and raised token cost by 72-394%. Gains appeared in only 17-36% of skill-project pairs.
- For some models, an equally long irrelevant skill reproduced most of the loss, so length alone hurts. For others, skill content itself cost 1.1-1.4%.
- "Anti-pattern rules outperformed example-heavy content." Skill rankings transferred weakly across models.

[arXiv 2608.23067](https://arxiv.org/abs/2608.23067)
- A search snippet reports that the Qwen model in that panel lost -2.3 points. I saw this only in the snippet, not in the abstract. - [search snippet of arXiv 2608.23067](https://arxiv.org/pdf/2608.23067)

**Small and open models**
- "Agent Skill Framework: Perspectives on the Potential of Small to Medium Language Models in Industrial Environments" (arXiv 2602.16653, v1 2026-02-18, v4 2026-10-15) tests open models from 270M to 80B. Very small models "frequently fail to retrieve or select the correct skills", while **30B-80B models gain substantial benefits**. Its tasks include Python programming problems. - [arXiv 2602.16653](https://arxiv.org/abs/2602.16653)
- "Evaluating Frontier-Model Agent Skills with Open-Weight Models in a Science Gateway" (arXiv 2611.31480, 2026-11-23) evaluates 21 open-weight models on 17 tasks.
  - Skills written for a frontier model "may not work with an open-weight solution". The authors adapt them with an eval harness that feeds recurring failures back to the frontier model that maintains the skills, which led to 5 skill changes.
  - The best open model scored 0.76 vs Claude's 0.82 on workflow building, and the abstract notes the 0.76 figure is garbled.
  - An initially significant ablation effect disappeared once controls were properly enforced.
  - [arXiv 2611.31480](https://arxiv.org/abs/2611.31480)
- SKILLER (arXiv 2608.10538) self-reports that Qwen3.5-4B with RL-extracted skills beats Qwen3.5-9B with human-authored skills on SWE-Skills-Bench. I saw this only in a search snippet and did not verify it. - [arXiv 2608.10538](https://arxiv.org/html/2608.10538v2)
- Pi's docs concede "A model might fail to load a relevant skill". - [pi-mono skills.md](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/skills.md)

**Vendor posts**
- Anthropic's launch post makes no quantified performance or token-saving claims. - [Anthropic Engineering](https://www.anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills)
- obra/superpowers says agents "work autonomously for a couple hours at a time without deviating from the plan", with no supporting data. - [obra/superpowers](https://github.com/obra/superpowers)

### Inferences
- For coding, a realistic expected gain from good curated skills is around +10 pp on frontier and mid-size models. The gain is concentrated where the model lacks procedural or project-specific knowledge, such as new APIs or in-house workflows. It is not concentrated on generic coding skills the model already has.
- For a 27B model through OpenCode, the risk is in selection and length, not in the content. The model may not call the `skill` tool (Vercel: 56% non-invocation even for a frontier model), and long bodies hurt through length alone (Signal or Noise). The most transferable design is:
  - the harness or user forces the load (`@skill-id`, slash command, or the agent's prompt naming the skill) instead of the model choosing;
  - bodies are compact and lean on anti-patterns;
  - deterministic steps go into scripts.
- Never let the 27B write its own skills unchecked. Self-generated skills were net negative even for frontier models in SkillsBench.
- Any adoption should be measured with paired with-skill and without-skill runs plus a length-matched control, per the Signal or Noise recommendation. Gains do not transfer across models.

### Gaps
- No study I found isolates a roughly 27B dense model in an OpenCode-like harness with skills on SWE-type tasks.
- I could not read the per-model invocation rates in SkillsBench Appendix K.
- The Vercel model and sample size are unknown.

## 4. Public skill collections for software engineering, and which kinds of skills are most useful for coding

### Takeaway
The official anthropics/skills repo is mostly document, design and meta skills (docx/pdf/pptx/xlsx, frontend-design, mcp-builder, webapp-testing, skill-creator). Very few of its skills are software-engineering process skills. The dominant software-engineering collection is obra/superpowers, a methodology packaged as skills: brainstorm, then plan, then execute through subagents, then TDD, then systematic debugging, then verification before completion, then code review. It is very popular, but its effectiveness claims have no supporting data. The skill types with independent evidence behind them are procedural and verification-oriented: workflows with validate-fix loops, scripts for deterministic steps, and anti-pattern rules.

### Cited Findings
- anthropics/skills (203k stars as of 2026-12-01) contains: academy-guide, algorithmic-art, brand-guidelines, canvas-design, claude-api, discernment-nudge, doc-coauthoring, docx, frontend-design, internal-comms, mcp-builder, pdf, pptx, skill-creator, slack-gif-creator, theme-factory, web-artifacts-builder, webapp-testing, xlsx. - [GitHub API, anthropics/skills](https://github.com/anthropics/skills)
- obra/superpowers (331k stars as of 2026-12-01) has these skills:
  - Testing: test-driven-development
  - Debugging: systematic-debugging, verification-before-completion, diagnosing-superpowers
  - Collaboration: brainstorming, writing-plans, executing-plans, subagent-driven-development, dispatching-parallel-agents, requesting-code-review, receiving-code-review, using-git-worktrees, finishing-a-development-branch
  - Meta: writing-skills, using-superpowers

  [obra/superpowers](https://github.com/obra/superpowers)
- Superpowers bootstraps through a `using-superpowers` skill that harnesses inject at session start. Pi re-injects it after compaction. Hermes has no post-compaction hook, so "a long session that compacts can lose the bootstrap". This dependency on always-on injection shows that the methodology does not rely on the model choosing to load it. - [obra/superpowers](https://github.com/obra/superpowers)
- badlogic/pi-skills holds tool-wrapper skills: brave-search, browser-tools, gccli, gdcli, gmcli, transcribe, vscode, youtube-transcript. - [GitHub API, badlogic/pi-skills](https://github.com/badlogic/pi-skills)
- Anthropic recommends checklists that the model copies and ticks off, validator scripts with explicit error messages, and plan-validate-execute for batch or destructive changes. It says the feedback-loop pattern "greatly improves output quality", with no number given. - [Anthropic: Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)
- Among helpful web-dev skills, anti-pattern rules beat example-heavy content. - [arXiv 2608.23067](https://arxiv.org/abs/2608.23067)
- Vercel's conclusion was that skills suit "user-triggered, task-specific workflows" such as upgrades and migrations, while general framework knowledge belongs in AGENTS.md. - [Vercel blog](https://vercel.com/blog/agents-md-outperforms-skills-in-our-agent-evals)

### Inferences
- The most useful skills for coding are procedures the model would not follow unprompted, each with a machine check: run the repo's tests and lints, debug by reproduce-then-bisect-then-fix, verify before claiming done, and migration recipes for specific APIs. "Be a good engineer" style skills duplicate what the model already knows and mostly add length.
- The superpowers bootstrap shows that its authors themselves inject it at session start rather than relying on the model to load it.

### Gaps
- I found no independent eval of obra/superpowers or of individual TDD, debugging or review skills against a no-skill baseline.
- Star counts are not evidence of effectiveness.

## 5. Skills compared with AGENTS.md / CLAUDE.md, MCP tools, and slash commands or prompt templates

### Takeaway
These mechanisms differ in who decides when content enters context.

| Mechanism | When content enters context | Strengths | Weaknesses |
|---|---|---|---|
| AGENTS.md / CLAUDE.md | Always | Most reliable | Costs context every turn |
| Skills | When the model chooses | Cheap at rest | Reliability depends on the model invoking them |
| Slash commands | When the user chooses | Deterministic | Need a human |
| MCP | Tool schemas always in context | Adds executable capability | Schemas can be heavy |

The mechanisms are converging. Claude Code merged commands into skills, and every harness lets you force a skill load.

### Cited Findings
- On Next.js knowledge, an 8 KB AGENTS.md index scored 100% vs 79% for skills with explicit instructions and 53% for skills by default. - [Vercel blog](https://vercel.com/blog/agents-md-outperforms-skills-in-our-agent-evals)
- Claude Code says rules "that must hold every time" belong in hooks, not skills, because the hook runs "whether or not Claude is following the skill". - [Claude Code docs: Skills](https://code.claude.com/docs/en/skills)
- Claude Code: `.claude/commands/*.md` still work, and a skill with the same name wins. `disable-model-invocation: true` turns a skill into a pure slash command with no context cost. - [Claude Code docs: Skills](https://code.claude.com/docs/en/skills)
- MCP: GitHub's MCP server "famously consumes tens of thousands of tokens". Willison argues many MCPs could be a CLI plus a skill, because the model can run `--help`. - [Simon Willison](https://simonwillison.net/2025/Oct/16/claude-skills/)
- Codex's `agents/openai.yaml` can declare MCP server dependencies for a skill. Skills and MCP are complementary: the skill supplies the procedure and MCP supplies the capability. - [Codex: Build skills](https://learn.chatgpt.com/docs/build-skills)
- Anthropic says to reference MCP tools inside skills by their fully qualified name, such as `BigQuery:bigquery_schema`. - [Anthropic: Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)
- Pi positions skills between prompt templates and new executable integrations: "Use a skill when a workflow needs more context than a prompt template but does not need a new executable integration point." - [pi-mono skills.md](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/skills.md)

### Inferences
- For a context-limited 27B model:
  - Put a short, compressed index in AGENTS.md: which skills and scripts exist, and which to use for what.
  - Keep procedures as skills, loaded explicitly by the harness or user.
  - Enforce invariants with code (hooks or the MIMIR tools themselves), never with prose.

### Gaps
- I found no controlled study comparing all four mechanisms on the same coding tasks.

## 6. Known failure modes: skills not triggering, too many skills, conflicting instructions, context bloat, security

### Takeaway
Six failure modes are documented:
- Under-triggering, which is the most common.
- Description truncation once there are too many skills.
- Drift after the first response, or after compaction.
- Length-induced degradation.
- Self-generated skills.
- Supply-chain risk from third-party skills.

Vendor docs now ship tools that diagnose the first three.

### Cited Findings
- **Not triggering**:
  - Vercel: 56% non-invocation. - [Vercel blog](https://vercel.com/blog/agents-md-outperforms-skills-in-our-agent-evals)
  - Pi: "A model might fail to load a relevant skill". - [pi-mono](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/skills.md)
  - SkillsBench: harnesses "acknowledge Skills content but proceed without invoking it". - [SkillsBench v4](https://arxiv.org/html/2602.12670v4)
  - Claude Code's fixes: put the user's natural keywords in the description, confirm the skill shows under "What skills are available?", invoke with `/name`, and check for malformed YAML. Malformed YAML loads the body with empty metadata, so "Claude can't match against your description". - [Claude Code docs: Skills](https://code.claude.com/docs/en/skills)
- **Too many skills**:
  - Claude Code drops descriptions of least-used skills once the 1%-of-context budget is exceeded. - [Claude Code docs](https://code.claude.com/docs/en/skills)
  - Codex shortens descriptions, may omit skills, and shows a warning. - [Codex docs](https://learn.chatgpt.com/docs/build-skills)
  - SkillsBench shows 4+ skills give +10.1 pp vs +19.0 pp for 2-3. - [SkillsBench v4](https://arxiv.org/html/2602.12670v4)
- **Drift and compaction**: skill content is not re-read on later turns, and after compaction only the start of the skill may survive. Remedies are to word guidance so it applies to the whole task, put key rules first, re-invoke the skill, or move hard rules into hooks. - [Claude Code docs](https://code.claude.com/docs/en/skills)
- **Superpowers bootstrap loss**: Hermes has no post-compaction hook, so a long session can lose the bootstrap. - [obra/superpowers](https://github.com/obra/superpowers)
- **Context bloat and length**:
  - A length-matched irrelevant skill reproduced most of the pass-rate loss for some models, and token cost rose 72-394%. - [arXiv 2608.23067](https://arxiv.org/abs/2608.23067)
  - "Comprehensive" skills gave only +0.7 pp. - [SkillsBench v4](https://arxiv.org/html/2602.12670v4)
  - Deeply nested references lead to partial reads with `head -100`. - [Anthropic best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)
- **Conflicting skills**:
  - Codex does not merge same-named skills; both appear in selectors. - [Codex docs](https://learn.chatgpt.com/docs/build-skills)
  - Pi keeps the first discovered skill and warns. - [pi-mono](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/skills.md)
  - In OpenCode, later sources override earlier ones by ID. - [OpenCode docs](https://opencode.ai/docs/skills/)
  - Anthropic warns against offering "too many options" inside one skill. - [Anthropic best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)
  - I found no study of conflicts between different skills' instructions.
- **Over-triggering**: fix it by making the description more specific, or set `disable-model-invocation: true`. - [Claude Code docs](https://code.claude.com/docs/en/skills)
- **Security**:
  - Anthropic: install only from trusted sources, and know that malicious skills can direct the agent to exfiltrate data. - [Anthropic Engineering](https://www.anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills)
  - Pi: review project skills before granting trust. - [pi-mono](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/skills.md)
  - Prevalence figures from arXiv search snippets (**not verified against the full papers, and the paper-to-figure mapping is uncertain**):
    - 26.1% of 31,132 marketplace skills had at least one vulnerability. Attributed to [arXiv 2601.10338](https://arxiv.org/html/2601.10338v1).
    - 157 malicious skills were behaviourally confirmed out of 98,380 (about 0.16%).
    - 13.4% of 3,984 ClawHub and skills.sh skills had a critical flaw.
    - Scanners flag up to 46.8% as malicious, which one paper argues is an overcount.
    - These come from the result set including [arXiv 2602.06547](https://arxiv.org/html/2602.06547v1), [arXiv 2605.28588](https://arxiv.org/html/2605.28588) and [arXiv 2602.20156](https://arxiv.org/pdf/2602.20156v3).

### Inferences
- Small models make the trigger failure worse: Agent Skill Framework found small models often fail to select skills. The robust design for the 27B is to have code decide which skill applies, for example when MIMIR's router classifies the request, and inject the body. The model should not have to choose from a list.
- Skills are a supply-chain surface. Vendored, reviewed skills in the repo are safer than skills installed from a marketplace.

### Gaps
- I found no quantitative trigger-rate study by model size.
- The security prevalence numbers need verification against the full papers.
