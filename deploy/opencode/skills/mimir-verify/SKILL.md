---
name: mimir-verify
description: Check work before calling it done. Use before saying a change is finished, fixed, passing or ready.
---

# Before saying done

No claim without fresh evidence: a command that ran after the last edit, whose output you read.

| Claim | Evidence it needs |
| --- | --- |
| Builds | `go vet ./...` exit 0 (`go build` skips `_test.go`; only vet or test proves tests compile) |
| Tests pass | `mimir_check_repo` says all checks pass; it runs the repo's tests against its test database |
| Bug fixed | a test that failed before the change and passes after |
| Matches the outside API | names equal to `docs/external/*.md` |
| Ticket done | every line of the ticket checked off against the diff |

Never:
- say done, fixed, working or "should work" before the evidence exists
- count a test you wrote as proof on its own
- hide a failing check, a skipped step or a check that did not run

Do:
1. `mimir_check_repo` with the repository path and the ticket text. "Did not run" is not a pass.
2. A failure: fix that and run it again. The same failure twice: stop and report it.
3. Ask the `reviewer` subagent with the ticket text; fix every Critical and Important finding once, then check again.
4. Report what ran, what passed, and anything not verified, in plain words.
