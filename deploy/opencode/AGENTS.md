# Working with MIMIR

The `mimir` tools do the reading so you do not have to. Use them before reading many files yourself.

- A ticket: `mimir.recall` with its key words first, then `mimir.plan_ticket` with the full ticket text. Commands: /ticket.
- A pasted error, log line or stack trace: `mimir.locate_error` first.
- How a feature works: `mimir.map_flow`. Go symbols, callers and package APIs: the `gopls` tools (`go_search`, `go_symbol_references`, `go_package_api`, `go_file_context`) before grep.
- Pods, logs, anything live: `mimir.cluster` (read-only). Commands: /live.
- One change in one repository: `mimir.code_change` first. Commands: /fix.

Outside APIs:
- Facts already found live in the repository's `docs/external/*.md` and are authoritative. Read them before writing code against the API.
- Meta: start at https://developers.facebook.com/llms.txt, follow it to the product index, and fetch only the `.md` page it links. Never construct a docs URL; a 404 is not a source.
- Other vendors: `mimir.recall`, then `mimir.docs`.
- When you find the fields for an endpoint, write `docs/external/<vendor>-<endpoint>.md` at once: source URL, method, path, version, content type and the exact field names.

Before saying done: `mimir.check_repo` with the repository path, then ask the `reviewer` subagent with the ticket text. Fix only what they report; the same failure twice, stop. Commands: /verify.

Keep answers short. Cite files as path:line.
