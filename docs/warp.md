# Warp integration

Implements ADR-001 section 16. Setup lives in
[../deploy/cloudflared/README.md](../deploy/cloudflared/README.md); this covers
what the integration is and is not.

## What it is

Warp is configured with MIMIR's authenticated OpenAI-compatible HTTPS endpoint as
a custom BYOK model. Warp keeps its own terminal UX and its own agent loop, and
gets its model responses from the local machine.

The commands Warp then runs execute locally, so they use your VPN, internal DNS,
kubeconfig, SDM authentication, shell environment, and repository checkouts
(ADR 16.3). The endpoint only supplies text.

## Two modes

With `api.facade_agent_mode: false` the facade is a model gateway: Warp keeps
its own agent loop and MIMIR only supplies text, with its terminal
conventions added to the system prompt.

With `api.facade_agent_mode: true` MIMIR is the agent. Each message is
classified by kind (locate, trace, explain, gap, scope, plan, investigate,
change, build, live, draft, revise, continue, chat), the evidence for that kind is computed, and the answer is
built from it. Progress goes to `reasoning_content`, the answer to `content`.

A **change** request ("fix the failing VAT test", "rename X to Y", "get()
should raise LookupError") runs the coding procedure in a fresh worktree
(see [procedure.md](procedure.md)). The answer is the outcome, the test
counts before and after, the diff, and the command that applies it to your
checkout. MIMIR never writes to the checkout itself.

## One agent for the whole conversation

You do not pick a flow. Each message is routed by rules first, then by the
decider, and the conversation carries what came before:

- **A ticket to map** ("this is the ticket, let's map what we have to do",
  "plan out this ticket", or to-do wording with a ticket pasted) is
  investigated and planned into steps per repository, and nothing is changed.
  The answer starts with `**Plan:**` and the plan is kept under
  `~/.mimir/plans/`.
- **A go-ahead** right after a plan ("ok do it", "go ahead", "do step 2",
  "do steps 1 and 3") builds that same plan, or only the steps named plus
  the steps they depend on. A go-ahead with no plan before it is not
  treated as one.
- **A pasted error** (a log line, JSON log, Python traceback, Go panic, or
  JS stack) is traced to the code first: the constant parts of each message
  and every stack frame are looked up with `git grep` at origin's commit in
  every repository on this machine. The lines that raise it are given to the
  answer and listed under it. When nothing matches, the answer says so.
  With pod or kubectl words, the cluster is read too.
- **A screenshot** is read by the model at `models.routing.vision`, for
  example a `qwen2.5vl:7b` profile in Ollama. Its text joins the message and
  is routed like pasted text. With no vision model set, the answer says the
  screenshot was not read instead of answering without it.

The terminal (`mimir`) handles a ticket to map and a go-ahead in the same
way, for the checkout you are standing in. The MCP `build_feature` tool
takes `plan_only` and `steps` for the same two turns.

## Security

A valid API key buys model responses and nothing else. Every privileged route
refuses non-loopback callers regardless of credentials, and `X-Forwarded-For` is
ignored so it cannot be used to claim loopback. Rate limiting is per key inside
MIMIR, with an optional Cloudflare rule in front.

If you want a second factor ahead of the key, put Cloudflare Access on the
hostname.

## MCP

`mimir mcp` exposes the same capability as explicit tools for an agent that
keeps its own loop: `construct_command`, `search_code`, `investigate`,
`code_task`, `map_flow` and `build_feature`. `code_task` runs the coding
procedure first and falls back to the coding loop only when the procedure is
blocked.

## Caveats

Availability depends on the Mac being awake and on the network, the tunnel
running, and enough free memory for the model (ADR 22.3). There is no SLA. Warp
cloud-agent runs have different limitations from interactive use; interactive use
is what this targets.
