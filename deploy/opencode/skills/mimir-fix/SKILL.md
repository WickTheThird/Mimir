---
name: mimir-fix
description: Fix a bug or make one change in one repository. Use for a failing test, a pasted error, or a small, clear change.
---

# One change, checked

Never:
- edit before you can say which line raises the error or which function must change
- write the only test that decides whether you are done
- try a third variation after the same check failed twice; stop and report
- touch files the change does not need

Do, in order:
1. For a pasted error or stack trace: `mimir_locate_error` first. For "where is X": `grep` or `mimir_map_flow`.
2. Try `mimir_code_change` with one clear instruction, the repository path and the test command if you know it. It runs a tested procedure in a separate worktree and returns the diff and the command to apply it.
3. If it reports Blocked, make the change yourself: the smallest edit that fixes the cause.
4. Run `mimir_check_repo` with the repository path and the ticket text. Fix only what it reports. If it says Stop, stop.

Report: the cause in one sentence, the change by file, and the check result.
