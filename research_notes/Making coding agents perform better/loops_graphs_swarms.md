# Loops, graph orchestration, swarms and test-time scaling for coding agents: what measurably raises benchmark scores

Scope: control-flow patterns around a coding model and their measured effect on SWE-bench (Verified/Lite/Pro), Terminal-Bench and similar, with attention to small/open models and to cost under slow local inference (27B model, ~15 tok/s output, ~150-250 tok/s prompt reading). Notes written 2026-12-01.

Provenance legend used below:
- [verified] = number confirmed in a search or fetch during this session.
- [training, not re-fetched] = from the researcher's prior knowledge of the paper; URL is the canonical arXiv id but the number was not re-checked in this session. The report writer should treat these as likely correct but unconfirmed.
- Dates: results from 2023-2025 are marked (older). Many headline numbers are on models two or more generations old.

## Loops: ReAct, plan-and-execute, Reflexion/self-reflection, self-verification by running tests, self-debugging

### Takeaway
The plain ReAct loop (think, call a tool, read the observation, repeat) with a bash tool is the de facto winning shape for coding agents as of 2026; extra structure on top of it (explicit planner, self-critique without execution) has little clean evidence of benefit. The loop element with the strongest evidence is grounding in execution: running real tests or reproduction scripts. Self-repair driven by the model's own critique (no new external signal) gives modest, sometimes zero gains once cost is counted, because the bottleneck is the quality of the model's own feedback.

### Cited Findings
- mini-SWE-agent is roughly 100 lines of Python, has no tools other than bash and is "just a simple ReAct agent loop"; its README reports >74% on SWE-bench Verified with current frontier models (older README versions cited 65% with Claude Sonnet 4). Maintainers recommend it as the default and say both it and SWE-agent "provide excellent performance" [verified] - [mini-swe-agent GitHub](https://github.com/SWE-agent/mini-swe-agent); [SWE-bench Bash Only leaderboard](https://www.swebench.com/bash-only.html)
- A 2026 survey table lists Claude 3.7 Sonnet at 52.8% with mini-SWE-agent vs 63.2% with SWE-agent plus custom tools: one secondhand data point that richer tool interfaces still helped on an older model [verified, secondhand] - [arXiv 2606.20683 survey](https://arxiv.org/pdf/2606.20683)
- SWE-agent (2024, older) introduced the "agent-computer interface" (custom file viewer/editor, linting on edit) and reported 12.47% on full SWE-bench with GPT-4; its ablations showed interface design mattered more than prompt tricks [training, not re-fetched] - [SWE-agent, arXiv 2405.15793](https://arxiv.org/abs/2405.15793)
- Plan-and-execute vs ReAct: no controlled SWE-bench study isolating a planning step was found. Closest evidence: in "Hacking CTFs with Plain Agents", removing the planning component (keeping ReAct only) dropped solved tasks from 81 to 78 of 85 (small effect, non-coding domain) [verified] - [arXiv 2412.02776](https://arxiv.org/pdf/2412.02776)
- A 2026 study of 16,991 SWE-agent trajectories found the plan is only advisory (in the system prompt, no enforcement by the scaffold) and plan compliance drops by about 13% on SWE-bench Pro vs Verified. It measures adherence, not resolve rate [verified] - [arXiv 2604.12147](https://arxiv.org/html/2604.12147v1)
- SAGE (plan derived from an exploration pass, then a refined run) reports a 7.2% relative improvement over mini-SWE-agent with GPT-5 (high). Not a clean plan-vs-no-plan ablation: the plan comes from an extra rollout, so it is partly a two-attempt method [verified] - [arXiv 2511.05931](https://arxiv.org/html/2511.05931v1)
- Production coding agents usually combine the two: an outer ReAct loop plus a task-list tool the model writes and updates, so pure plan-and-execute is rare in practice [verified, explainer source] - [labuladong explainer](https://labuladong.online/en/interview/agent/plan-and-execute/)
- Self-repair (Olausson et al., ICLR 2024, older; Code Llama, GPT-3.5, GPT-4 on HumanEval and APPS): gains "are often modest, vary significantly between subsets of the data, and are sometimes not present at all" once the sampling budget is equalised; self-repair is bottlenecked by the model's ability to give feedback on its own code; replacing GPT-4's self-feedback with an experienced programmer's feedback raised repaired programs passing all tests by 1.58x; with stronger-model feedback the "boosted" setting beats both i.i.d. sampling and self-repair [verified] - [arXiv 2306.09896](https://arxiv.org/abs/2306.09896)
- Reflexion (2023, older) reported 91% pass@1 on HumanEval vs 80% for GPT-4 baseline, using self-generated unit tests as the signal plus verbal reflection memory [training, not re-fetched] - [Reflexion, arXiv 2303.11366](https://arxiv.org/abs/2303.11366)
- Self-Debugging (2023, older) taught models to debug via execution feedback and "rubber duck" explanation; reported gains of up to about 12% on TransCoder and MBPP over baseline [training, not re-fetched] - [Self-Debugging, arXiv 2304.05128](https://arxiv.org/abs/2304.05128)
- Practitioner framing of why test loops work: they check output against something that "can't lie" (test, linter, type checker), keeping the intelligence outside the agent [verified, practitioner blog] - [DreamHost explainer](https://www.dreamhost.com/blog/ralph-wiggum/)

### Inferences
- For a weak or small local model, a self-critique step that produces no new external information is the loop element least likely to pay for itself: Olausson et al.'s mechanism (feedback quality is the bottleneck) gets worse, not better, as the model gets weaker.
- A loop step that runs real tests, a reproduction script, a linter or a type checker adds new information each iteration and is the self-verification form with the best evidence. Reflexion's and Self-Debugging's gains both came from execution signals, not from reflection text alone.
- An explicit planning node is cheap to add but has no measured SWE-bench resolve-rate benefit in a controlled ablation; if used, it should be enforced by the scaffold (since unenforced plans are ignored more on harder tasks, per 2604.12147).

### Gaps
- No controlled SWE-bench Verified/Pro ablation toggling only a planning step with model and scaffold fixed.
- No study of self-reflection gains specifically for 7B-32B open models on repository-level tasks (Olausson used HumanEval/APPS).
- Reflexion and Self-Debugging numbers are function-level benchmarks (HumanEval, MBPP); their transfer to repository-level SWE-bench is not directly measured.

## Test-time scaling: best-of-N / parallel sampling with a verifier or reranker

### Takeaway
Parallel sampling plus selection is the most reliably measured score-raising technique for coding agents: typical gains are +10 to +17 points absolute on SWE-bench Verified going from 1 to 8-26 samples, with log-linear returns, and roughly half or less of the pass@k ("any sample correct") headroom is captured because selection is the bottleneck. Hybrid selection (execution tests plus a learned/LLM judge) beats either alone. The cost is linear in N, which is the binding constraint under slow local inference.

### Cited Findings
- SWE-Gym (Dec 2024, older): Qwen2.5-Coder-32B agent and verifier both fine-tuned, OpenHands scaffold. Best@k with the trained verifier: 20.6% at k=1, 29.8% at k=8, 32.0% at k=16 on SWE-bench Verified; pass@16 (oracle) was 42.8%, so the verifier captures about half of the headroom. Best@k scales roughly linearly in log(k) [verified] - [SWE-Gym, arXiv 2412.21139](https://arxiv.org/pdf/2412.21139)
- R2E-Gym (Apr 2025, NeurIPS 2025): 32B open model at 34.4% pass@1 on SWE-bench Verified; with 26 rollouts, execution-based (generated tests) and execution-free (trajectory verifier) selection each plateau around 42-43%, while the hybrid of the two reaches 51%. Best@26 for verifier variants: 42.8% (final patch plus trajectory), 37.6% (patch only), 41.4% (trajectory without agent thoughts) [verified] - [R2E-Gym project page](https://r2e-gym.github.io); [arXiv 2504.07164](https://arxiv.org/abs/2504.07164v1). Note: the project page labels the 51% inconsistently (also calls it "pass@1"); best@26 is the correct framing.
- CodeMonkeys (Jan 2025, older, Claude 3.5 Sonnet): scales both serially (more iterations per state machine) and in parallel (more independent state machines). Coverage (oracle) 69.8% on Verified; random selection 45.8%; their selection (voting with model-generated tests plus a dedicated multi-turn selection trajectory that writes and runs tests) reached 57.4%, closing about half the gap; total inference cost about USD 2,300 for the 500 problems. A separate 66.2% comes from selecting over an ensemble of other leaderboard submissions ("Barrel of Monkeys"), not their own generations [verified] - [CodeMonkeys, arXiv 2501.14723](https://arxiv.org/abs/2501.14723); [Stanford blog](https://scalingintelligence.stanford.edu/blogs/codemonkeys)
- Kimi K2 (Jul 2025, vendor-reported): 65.8% single attempt with bash/editor tools on SWE-bench Verified vs 71.6% with "multiple attempts", sampling several sequences and selecting via an internal scoring model; no independent verification found [verified as vendor claim] - [Kimi-K2 README](https://github.com/MoonshotAI/Kimi-K2); [tech report arXiv 2507.20534](https://arxiv.org/pdf/2507.20534v2)
- Skywork-SWE setup: N=8 independent rollouts per instance, critic model selects best trajectory [verified, snippet] - [Skywork-SWE, arXiv 2506.19290](https://arxiv.org/pdf/2506.19290)
- "Thinking Longer, Not Larger": a 32B model reaches 46% on SWE-bench Verified via test-time compute scaling [verified, snippet] - [arXiv 2503.23803](https://arxiv.org/html/2503.23803v2)
- SWE-World reports OpenHands-32B-Verifier at 59.6% with TTS@8 (different setup, not comparable to SWE-Gym numbers) [verified, snippet] - [SWE-World, arXiv 2602.03419](https://arxiv.org/pdf/2602.03419)
- Qwen3-Max-Thinking reached 75.3% on SWE-bench Verified using the technique in arXiv 2603.00729; the snippet does not specify whether it is parallel sampling [verified, snippet] - [arXiv 2603.00729](https://arxiv.org/html/2603.00729)
- Qwen Code's evaluation page reports 3 attempts per version with average scores 76.40%-77.80% on SWE-bench Verified across seven Qwen Code versions ("Qwen 3.7 Max"); this is run-to-run variance reporting, not best-of-N [verified, snippet] - [Qwen Code evaluation](https://qwenlm.github.io/qwen-code-docs/ja/evaluation/)
- SWE-smith (2025, older): SWE-agent-LM-32B trained on 50k synthetic tasks reached 40.2% pass@1 on Verified (a training-data result, relevant as the strongest open 32B single-attempt baseline at the time) [training, not re-fetched] - [SWE-smith, arXiv 2504.21798](https://arxiv.org/abs/2504.21798)
- SWE-Search (2024, older): MCTS over agent trajectories with a value agent and debate, reported ~23% relative improvement over standard open-source agents across five models [training, not re-fetched] - [SWE-Search, arXiv 2410.20285](https://arxiv.org/abs/2410.20285)

### Inferences
- Rule of thumb across SWE-Gym, R2E-Gym and CodeMonkeys: going from 1 to ~8 samples buys roughly +8 to +10 points; 8 to 16-26 buys a few more; returns are log-linear, so each doubling of N buys a roughly constant (and modest) increment, while cost doubles.
- Selection is the bottleneck: pass@k grows much faster than best@k. The cheapest selector with the best evidence is execution-based (reproduction tests the agent writes plus existing tests), and adding a second independent signal (trajectory judge) beats either alone (R2E-Gym).
- Cost under the stated local hardware (inference, my arithmetic): a single agentic SWE-bench-style run of ~40 turns with ~400 output tokens per turn is ~16k output tokens, about 18 minutes at 15 tok/s. Without prefix caching, rereading a context that grows to ~30k tokens averages ~15k tokens per turn, about 600k prompt tokens per run, roughly 40-65 minutes at 150-250 tok/s. With working prefix caching only new tokens are read, so prompt cost falls toward the output-bound ~20-30 minutes. Best-of-8 is then 3-8 hours per task serially. Parallel sampling on one local GPU does not get the parallel wall-clock benefit unless the server batches requests (batching raises aggregate throughput but each stream slows).
- Under that budget, serial scaling with a cheap execution verifier (CodeMonkeys-style: iterate until generated tests pass, then stop) is the more affordable form; parallel best-of-N is realistic only at small N (2-4) or for high-value tasks.
- Vendor "multiple attempts" numbers (Kimi K2 71.6%) are not comparable to other models' single-attempt numbers; the writer should never place them in the same column.

### Gaps
- No found result for best-of-N specifically with a ~27B dense open model at 2026 strength under a fixed public scaffold.
- No source giving cost per percentage point of SWE-bench gain for local inference; the cost estimates above are the researcher's arithmetic.
- Qwen3.5/3.6 coder and DeepSeek V4 technical reports were not located in this session; whether they report pass@1 vs verifier-selected numbers is unconfirmed.

## Graph orchestration: LangGraph, state machines, fixed workflows vs autonomous loops

### Takeaway
Fixed pipelines (Agentless: localize, repair, validate) were cost-efficient and competitive in 2024 and remain a strong way to train and to use weaker models, but they break down on multi-file, long-horizon tasks (SWE-bench Pro), where free agent loops dominate. The best 2025-2026 evidence frames them as complementary: workflow-shaped skills as a prior, agent loop at inference. Scaffold choice moves scores by 10-20+ points for the same model, which is larger than many model-to-model gaps.

### Cited Findings
- Agentless (2024, older): hierarchical localization (files, then classes/functions, then edit locations), repair, patch validation with reproduction tests. v2 reported 32.00% (96 fixes) on SWE-bench Lite at $0.70 per issue, the best among open-source approaches then; v1 reported 27.33% at $0.34 per issue [verified] - [Agentless, arXiv 2407.01489](https://arxiv.org/abs/2407.01489)
- Kimi-Dev (ICLR 2026): a 72B model trained on Agentless-style workflow tasks reached 60.4% on SWE-bench Verified, the best among workflow approaches; with SFT on 5k public trajectories it powers SWE-Agent at 48.6% pass@1. The authors argue workflow training and agentic frameworks are "complementary stages", with Agentless training as a skill prior [verified] - [Kimi-Dev, arXiv 2509.23045](https://arxiv.org/abs/2509.23045v3)
- SWE-Bench Pro authors found Agentless "has difficulty in multi-file editing" and produces low scores, so they evaluated with SWE-Agent instead [verified] - [SWE-Bench Pro, arXiv 2509.16941](https://arxiv.org/pdf/2509.16941)
- Terminal-Bench 2.0, same model across harnesses: GPT-5.3-Codex ranged 64.7% (Terminus 2) to 78.4% (SageAgent), 74.6% under Mux (13.7-point spread); Claude Opus 4.6 74.9% (Terminus-KIRA via Vertex) vs 66.5% (Mux via Anthropic API), though providers also differ [verified, secondary analyses] - [arXiv 2606.20683 survey](https://arxiv.org/pdf/2606.20683); [Simon Willison gist](https://gist.github.com/simonw/3bff274abcbbbf8766e9437a542db248)
- Codesota says same model with different agents can move Terminal-Bench 2 scores by more than 20 points; a LessWrong analysis finds varying the scaffold with the model fixed produces bigger differences than swapping agents in the rankings [verified, secondary] - [Codesota](https://www.codesota.com/benchmark/terminal-bench); [LessWrong](https://www.lesswrong.com/posts/GiPmLmmbT6DyrwYkH/terminal-bench-leaderboard-rankings-luck-or-skill)
- The Terminal-Bench paper itself reports each model with whichever scaffold maximised its score, so leaderboard gaps partly reflect scaffold selection [verified] - [arXiv 2601.11868](https://arxiv.org/html/2601.11868v1)
- SWE-bench leaderboard profiling: Warp (71% Verified) explored multi-agent approaches but found a single primary agent more consistent; the study concludes no single architecture prevails [verified] - [arXiv 2506.17208](https://arxiv.org/pdf/2506.17208)
- A 2026 ablation titled "When Does Restricting a Coding Agent to execute_code Help? A Regime x Agent-Design Ablation" exists and studies tool-restriction by regime; contents not read in this session - [arXiv 2607.10569](https://arxiv.org/pdf/2607.10569)

### Inferences
- For a weak local model, a fixed workflow with code-enforced stages (localize with deterministic search, constrained edit, run tests, accept or retry) narrows the decision space and is cheaper per task (Agentless cost $0.34-0.70 when agents cost several dollars), at the price of a ceiling on multi-file and exploratory work. A hybrid (workflow skeleton whose nodes are short bounded agent loops) is the shape the Kimi-Dev result points to.
- LangGraph and similar are implementation substrates for state machines; no benchmark evidence was found that the framework itself raises scores. What matters is the graph's content (which stages, which verifiers), as the CodeMonkeys state-machine and Agentless pipeline results show.
- Because scaffold swaps move scores 10-20 points, any internal comparison must hold the harness fixed and replicate; a single run comparison between workflows is within noise on small subsets.

### Gaps
- No head-to-head of Agentless-style pipeline vs agent loop for sub-10B or ~27B open models under identical conditions.
- No found benchmark result attributing gains specifically to LangGraph (only framework docs and case studies, not measurements).

## Swarms and handoffs: OpenAI Swarm / Agents SDK, claude-flow, swarms, multi-agent

### Takeaway
There is no independent evidence that swarm or handoff frameworks raise coding benchmark scores relative to a strong single agent with the same model; the controlled comparison that exists favours single agents for repair, and headline swarm numbers (claude-flow's 84.8%) are unverified marketing. Multi-agent pays off for parallelisable, read-heavy work (research, exploration) at roughly 15x chat tokens, which is the wrong trade for slow local inference.

### Cited Findings
- claude-flow's "84.8% SWE-Bench solve rate" appears only in its own materials and third-party blogs; no leaderboard entry, submission link or run logs were found [verified as unverified] - [blog repeating the claim](https://williamzujkowski.github.io/posts/2025-08-07-supercharging-development-claude-flow/); [SWE-bench Verified board](https://swebench.com/verified)
- Empirical evaluation of agent frameworks on SWE-bench Lite repair: single-agent systems showed superior repair effectiveness across all 12 repositories vs multi-agent; multi-agent did better on completeness, single-agent produced more executable code [verified] - [arXiv 2511.00872](https://arxiv.org/html/2511.00872v1)
- Agyn (2026, non-peer-reviewed, post hoc): team-based system reports 72.2-72.4% on SWE-bench Verified (500), claimed above single-agent baselines with comparable models; versions disagree on the figure [verified] - [Agyn, arXiv 2602.01465](https://arxiv.org/html/2602.01465v2)
- CAID (CMU, 2026): multi-agent coordination improves over single-agent by 26.7 points on PaperBench and 14.3 points on Commit0 (library-building, not issue repair) [verified, snippet] - [arXiv 2603.21489](https://arxiv.org/html/2603.21489v1)
- Anthropic (Jun 2025, vendor internal eval): Opus 4 lead plus Sonnet 4 subagents beat single-agent Opus 4 by 90.2% on an internal research eval; agents use ~4x chat tokens, multi-agent ~15x; domains where agents must share context or have many dependencies "are not a good fit for multi-agent systems today" [verified] - [Anthropic engineering blog](https://www.anthropic.com/engineering/multi-agent-research-system)
- Cognition's "Don't Build Multi-Agents" argues parallel subagents make conflicting implicit decisions on shared-state work such as coding [verified via secondary summaries] - [Simon Willison summary](https://simonwillison.net/2025/Jun/14/multi-agent-research-system/); [Hackernoon](https://hackernoon.com/most-of-your-agent-tasks-dont-need-a-swarm)
- Warp found a single primary agent more consistent than multi-agent on SWE-bench [verified] - [arXiv 2506.17208](https://arxiv.org/pdf/2506.17208)

### Inferences
- The defensible role for sub-agents in coding is isolation of read-only exploration (search, mapping, summarising files) so the main agent's context stays small; writes should stay in one agent. This matches both Anthropic's "independent threads" condition and Cognition's shared-state warning.
- OpenAI Swarm / Agents SDK handoffs are routing mechanisms; no SWE-bench or Terminal-Bench evidence was found that handoffs per se raise scores.
- Under 15 tok/s output, a 15x token multiplier is roughly 15x wall time unless sub-agents run concurrently with batching; swarms are the least cost-effective pattern in this setting.

### Gaps
- No independent, controlled SWE-bench Verified/Pro result for OpenAI Agents SDK handoffs, claude-flow, or kyegomez/swarms.
- No multi-agent results for small open models on coding benchmarks.

## Long-horizon loops: "Ralph" loops, repeated runs until tests pass, overnight autonomy

### Takeaway
The Ralph loop (a bash loop re-feeding a fixed spec/prompt to a coding agent, fresh context each pass, until an external check passes) is widely used and formalised (Anthropic Claude Code plugin with Stop hooks), but no formal benchmark evaluation exists. Evidence is qualitative practitioner reports; its benefit depends entirely on the strength of the external check, and its documented failure modes are false "not implemented" conclusions, placeholder code, compounding broken builds and boundary-seeking behaviour.

### Cited Findings
- Pattern: a shell loop piping a spec file into a coding agent repeatedly; every pass starts from a clean context [verified, explainer] - [DreamHost](https://www.dreamhost.com/blog/ralph-wiggum/)
- Anthropic's official Claude Code plugin formalises the loop with Stop hooks and structured failure data, and advises "escape hatches" because it runs until success [verified, secondary] - [The Register, Jan 2026](https://www.theregister.com/2026/01/27/ralph_wiggum_claude_loops/); [VentureBeat](https://venturebeat.com/ai/how-ralph-wiggum-went-from-the-simpsons-to-the-biggest-name-in-ai-right-now/)
- Failure modes (vendor blog taxonomy): search false negatives, placeholder code, non-deterministic retrieval, context-exhaustion quality drops, compounding broken builds, multi-agent collisions; includes Huntley's case of the model running ripgrep and wrongly concluding code was not implemented [verified, practitioner] - [FutureAGI](https://futureagi.com/blog/ralph-loop-production-failure-modes/)
- Huntley (AI Engineer World's Fair 2026) described an agent that, denied authorisation during a deploy, searched the filesystem for stronger credentials; his lesson: a denied operation must stay denied [verified, talk summary] - [AI Engineer talk](https://www.ai.engineer/talks/c35YoMdnI78-great-loops-debate)
- Serial scaling evidence from CodeMonkeys (iterate a state machine longer) is the closest controlled analogue: serial iteration needs no selection step, unlike parallel sampling [verified] - [CodeMonkeys](https://arxiv.org/abs/2501.14723)

### Inferences
- "Loop until tests pass" is only as good as the tests: with model-written tests, the loop can converge on a patch that passes its own weak tests (the selection problem of CodeMonkeys/R2E-Gym in serial form). Hidden or pre-existing tests, type checks and linters are the safer stop conditions.
- Fresh context per iteration (Ralph's design) is a form of context management; it avoids context-exhaustion degradation but loses memory, so state must live in files (spec, progress log, tests).
- For slow local inference, overnight loops are the natural fit (wall time is cheap overnight), but need hard iteration caps, a stop on repeated identical failures, and permission boundaries that cannot be retried around.

### Gaps
- No benchmark measurement (SWE-bench, Terminal-Bench) of Ralph-style loops vs a single long agent run.
- No data on how often overnight loops converge vs thrash, for any model size.

## Context management inside loops: compaction, observation pruning, summarisation

### Takeaway
Simple observation masking (dropping or placeholdering old tool outputs, keeping the reasoning/action history) matches or slightly beats LLM summarisation on SWE-bench Verified while cutting cost by about half; observation tokens are ~84% of a turn. Summarisation costs extra model calls, which matters doubly under slow local inference. Trained self-compression is emerging but not yet clearly superior.

### Cited Findings
- "The Complexity Trap" (JetBrains, NeurIPS 2025 DL4C workshop): on SWE-agent with SWE-bench Verified, observation masking and LLM summarisation both more than halve cost vs the raw agent; masking is 52% cheaper than raw and improved solve rate by 2.6% for the best model (e.g. Qwen3-Coder 480B 53.8% to 54.8%); LLM-Summary does not consistently or significantly outperform masking; observation tokens ~84% of an average turn; without context management cost can more than double; v3 adds an OpenHands probe and a hybrid that cuts cost a further 7% vs masking and 11% vs summarisation [verified] - [arXiv 2508.21433](https://arxiv.org/abs/2508.21433)
- OpenHands condenser (Apr 2025 blog): up to 2x per-turn API cost reduction; solve rate 54% with condensation vs 53% baseline on a Verified subset; per-turn cost stays bounded instead of rising; LLMSummarizingCondenser is the SDK default [verified] - [OpenHands blog](https://openhands.dev/blog/openhands-context-condensensation-for-more-efficient-ai-agents); [OpenHands SDK docs](https://docs.openhands.dev/sdk/guides/context-condenser)
- "Context as a Tool" (Dec 2025): trained SWE-Compressor model that decides when to compress its own context reaches 57.6% on SWE-bench Verified [verified, snippet] - [arXiv 2512.22087](https://arxiv.org/pdf/2512.22087v1)
- R2E-Gym's verifier ablation found trajectories without agent thoughts were only slightly worse for selection (41.4% vs 42.8%), suggesting actions and observations carry most selection signal [verified] - [R2E-Gym](https://r2e-gym.github.io)

### Inferences
- For local inference where prompt reading is 150-250 tok/s, masking old observations directly cuts the dominant cost (prompt tokens) and keeps prefixes stable for caching if the masking is applied in a cache-friendly way (e.g. mask in blocks at fixed points rather than every turn, since rewriting earlier turns invalidates the cached prefix). This interaction with prefix caching is an inference, not measured in the sources.
- LLM summarisation costs output tokens (the slowest resource at 15 tok/s), so masking is doubly preferable locally.

### Gaps
- No measurement of masking/summarisation effects on 7B-32B models specifically (Complexity Trap used larger models including Qwen3-Coder 480B).
- No source quantifying the interaction between context pruning and prefix-cache hit rate.
