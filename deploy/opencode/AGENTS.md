# Working with MIMIR

The `mimir` tools do the reading so you do not have to. Use them before reading many files yourself.

- A ticket: `mimir.recall` with its key words first, then `mimir.plan_ticket` with the full ticket text. Commands: /ticket.
- A vendor or outside API: `mimir.recall`, then `mimir.docs`. Never guess documentation URLs.
- A pasted error, log line or stack trace: `mimir.locate_error` first.
- How a feature works: `mimir.map_flow`.
- Pods, logs, anything live: `mimir.cluster` (read-only). Commands: /live.
- One change in one repository: `mimir.code_change` first. Commands: /fix.
- Before saying done: `mimir.check_repo` with the repo path and the ticket text; fix only what it reports; if it says Stop, stop. Commands: /verify.

Keep answers short. Cite files as path:line.
