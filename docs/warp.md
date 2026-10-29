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
classified by kind (locate, trace, explain, gap, scope, change, live, draft,
revise, chat), the evidence for that kind is computed, and the answer is
built from it. Progress goes to `reasoning_content`, the answer to `content`.

A **change** request ("fix the failing VAT test", "rename X to Y", "get()
should raise LookupError") runs the coding procedure in a fresh worktree
(see [procedure.md](procedure.md)). The answer is the outcome, the test
counts before and after, the diff, and the command that applies it to your
checkout. MIMIR never writes to the checkout itself.

## Security

A valid API key buys model responses and nothing else. Every privileged route
refuses non-loopback callers regardless of credentials, and `X-Forwarded-For` is
ignored so it cannot be used to claim loopback. Rate limiting is per key inside
MIMIR, with an optional Cloudflare rule in front.

If you want a second factor ahead of the key, put Cloudflare Access on the
hostname.

## MCP

`mimir mcp` exposes the same capability as explicit tools for an agent that
keeps its own loop: `construct_command`, `search_code`, `investigate` and
`code_task`. `code_task` runs the coding procedure first and falls back to
the coding loop only when the procedure is blocked.

## Caveats

Availability depends on the Mac being awake and on the network, the tunnel
running, and enough free memory for the model (ADR 22.3). There is no SLA. Warp
cloud-agent runs have different limitations from interactive use; interactive use
is what this targets.
