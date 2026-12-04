---
name: mimir-ticket
description: Turn a vague ticket into what to do. Use when the operator pastes a ticket or a short task description.
---

# Ticket to plan

Never:
- guess a vendor endpoint, field or documentation URL; a 404 is not a source
- answer a question the ticket asks the operator's team (charges, upload routes, account names); list it instead
- map code a one-off does not touch; decide the scope first
- call plan_ticket with only a ticket number; it needs the ticket text

Do, in order:
1. `mimir_recall` with the ticket's distinctive words (vendor, endpoint, customer, error). The operator may have solved it before; prefer what recall shows over what you remember.
2. Decide the scope in one line: a one-off action (a script, a curl, a manual step) or a code change. Say which.
3. For any outside API: `mimir_docs` with the vendor and the operation. Quote only what the page says.
4. For a code change: `mimir_plan_ticket` with the full ticket text and the repository name.
5. Answer with: what to do, step by step; the risks; and the open questions for the ticket owner, each one something only they can answer.

Keep it short. Cite files as path:line and docs by URL.
