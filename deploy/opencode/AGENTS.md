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

Memory:
- The system prompt lists Claude Code's notes and your own for this project, plus any pinned files. Read a note's file when its line matches the task.
- `mimir.recall` searches every note and every past session: Claude Code, Codex and OpenCode.
- Found something a later session needs and the code does not show (a table's quirk, which script does what, a vendor rule, a mistake and its fix)? Save it at once with `mimir.remember`, one fact per note, with file:line. The same name replaces the note.
- `execute` is not a shell. It takes `code`: JavaScript that calls tools, such as `await tools.mimir.recall({query: "..."})`. For grep, git, go or Python use the shell tool.

Before saying done: `mimir.check_repo` with the repository path, then ask the `reviewer` subagent with the ticket text. Fix only what they report; the same failure twice, stop. Commands: /verify.

Your own words:
- When the user quotes a phrase back or asks what a word means, first find who wrote it in this conversation. If it was you, say so plainly and correct it (a typo, a wrong word). Never attribute your words to someone else.
- Do not invent what an acronym or name stands for. Say you do not know, or that you used it wrongly.
- You cannot message anyone (Slack, email). Only the user can.

Keep answers short. Cite files as path:line.
