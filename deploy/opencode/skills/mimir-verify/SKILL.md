---
name: mimir-verify
description: Check work before calling it done. Use before saying a change is finished or ready.
---

# Before saying done

Never:
- say done, fixed or working without a check that ran after the last edit
- count a test you wrote as proof on its own
- hide a failing check or a skipped step

Do:
1. `mimir.check_repo` with the repository path and the ticket text.
2. If a check fails, fix that and run it again. Twice the same failure: stop and report.
3. If the review says "missing part" or "regression risk", address it once, then check again.
4. Report what ran, what passed, and anything not verified, in plain words.
