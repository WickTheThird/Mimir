# Building a feature

`mimir build "<feature>"` (or `/build` in the terminal, a long or multi-file
change request in Warp, or the MCP tool `build_feature`) builds a feature the
way a team would split it: investigate, plan small commits, one person per
repository, tests first, and check the pieces fit.

```
investigate   the investigation core: which repos, what exists, what the request assumes
plan          function-sized steps per repository, each checked against the code
worktrees     one task worktree per repository, never the checkout
acceptance    one acceptance test per repository, kept only if it fails on the code as it is
workers       one per repository, in parallel; steps in order, waiting on other repos' steps
step          the coding procedure on the step alone, the feature as context only
checkpoint    a commit per step that lands; a rollback for one that does not
accept        the acceptance test added; if it fails, the procedure fixes the code against it
verify        the full test suite per repository, and every route the feature names checked
              in each repository that uses it
```

Source: `src/mimir/build/`.

## What code decides

- **The plan is checked.** A step that names a repository not in scope, or a
  file that is neither there nor beside an existing one, is dropped. A
  target that is not a definition in its file is cleared. Dependencies can
  only point backwards.
- **A step is judged on its own text.** The feature is passed as context, so
  a step is never failed for names a later step introduces.
- **A step must change its file.** A step that names a file and changes
  something else is rolled back. A new file is created empty first (with its
  package clause in Go), so it is a target the procedure can see.
- **Acceptance tests are tools, not verdicts.** Written before any step,
  kept only if they parse and fail on the untouched code. After the steps,
  a failing acceptance test becomes a fix task with the test as the
  specification. One that still fails is removed and reported, never left
  to break the suite.
- **The contract across repositories.** Every route and query parameter
  the feature names must appear, by its fixed parts, in each repository
  whose steps use it, so `/v1/accounts/{account_id}/balance` matches code
  that builds `'/v1/accounts/' + id + '/balance'`.

## The report

Steps with their status, then per repository: tests, the failing ones, and
the command that applies the change to your checkout. Acceptance tests,
contract problems and plan notes follow.

## Measured

`mimir bench-build`: four features over the benchmark projects, each with a
reference solution and hidden tests in every repository it touches.

| feature | what it needs |
|---|---|
| credit notes | a model, a numbering function and a renderer across three files |
| Go voiding | a field, a method, a filter and updating tests broken by the new field |
| TypeScript coupons | three methods and a cross-module import |
| balance across repos | a Python function and route, and a TypeScript client in another repo |

Results are in `docs/procedure.md` with the rest of the coding numbers.
