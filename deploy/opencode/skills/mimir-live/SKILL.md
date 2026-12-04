---
name: mimir-live
description: Investigate a live service problem from an error, logs or a screenshot. Use when the operator asks why something fails in a cluster.
---

# Live problem, read-only

Never:
- run kubectl or any command that changes the cluster: no apply, delete, edit, scale, rollout restart, exec
- blame the code before you have the line that raises the error
- report a cause you did not see in logs, events or code

Do, in order:
1. `mimir_locate_error` with the pasted error, to find the code that raises it.
2. `mimir_cluster` with the service and the question; it only reads.
3. `mimir_recall` with the error text; the operator may have seen it before.
4. Answer: what fails, the evidence (log line, event, path:line), the likely cause, and the next read-only check if it is not settled.
