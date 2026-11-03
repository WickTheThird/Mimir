# The coding procedure

A coding task is carried out as a fixed procedure, not as a free tool loop.
Code decides every step. The model is asked one thing: the new source for
code that code has already found.

```
reproduce   run the tests in the worktree, record what fails
direct      a rename or a removal is done by code, no model involved
locate      rank files by tracebacks, named paths, identifiers, words, imports
already?    a closed-set decision, only when nothing fails and nothing is new
edit        three candidates per round, each checked by syntax and tests
repair      the best candidate becomes the next round's starting point
stop        all tests pass and every new name the task introduces exists
```

Source: `src/mimir/agent/procedure.py`. Entry points:

- `/code <task>` in the terminal: a change request runs the procedure; a
  question still goes to the coding loop.
- `/v1` behind Warp: a change request (kind `change`) runs the procedure in a
  fresh worktree and answers with the report, the diff and the command that
  applies it. The model writes none of that answer.
- MCP `code_task`: the procedure first, the coding loop only when it is
  blocked, with the procedure's report as the starting context.

## Why a procedure

The free loop leaves every decision to the model: which file to read, how
to quote the text to replace, when to run the tests, when to stop. On the
benchmark below it guessed `src/main.rs` and `lib/amount.rb` in a Python
repository, and lost edits to quoted text that did not match the file.
Those are not coding mistakes. They are decisions with a small, known
answer set, which ADR-004 assigns to code.

What the procedure takes away from the model:

| decision | made by |
|---|---|
| which files matter | ranking over tracebacks, paths, identifiers, words, imports |
| what the failure says | the test run, and a computed expected-versus-actual line |
| where an edit lands | a target from a closed list, enforced by the output schema |
| whether an edit is kept | syntax check, then the test suite |
| which attempt to build on | the fewest failing tests |
| renames and removals | code: word-boundary rename, syntax-tree removal |
| whether the task is done | tests pass and every name the task introduces is defined |
| whether it was already done | a closed-set decision, never the generative answer |

## Two edit forms

- **symbol**: the model picks a function, method, class, constant, the
  import block or the end of a file from a list given in the schema, and
  writes its whole new source. Code splices it in by syntax tree. Nothing
  has to be copied character for character.
- **replace**: find and replace, matched tolerantly (line numbers stripped,
  indentation ignored) for files that are not Python and for new files.

Each round draws symbol at temperature 0, replace at temperature 0, then
symbol at 0.7. The tests choose.

## Languages

One parser, tree-sitter, gives every step the structure of the file
whatever the language: Python, Go, TypeScript and JavaScript, Rust, Java,
Kotlin, Ruby, C and C++, Swift, PHP, C#, Scala, Lua (`agent/syntax.py`).
From it come:

- edit targets: functions, methods named by their type (`Store.Get`),
  types, constants, the import block;
- the syntax check that undoes a broken edit;
- the fingerprint that ignores comments, layout and quote style, so a
  cosmetic rewrite is undone and a pasted duplicate is found;
- removal by code, including a Go method's doc comment and a TypeScript
  `test(...)` call with its named import.

Per language on top of that:

| | test command | failures read from | imports | layout |
|---|---|---|---|---|
| Python | pytest | `FAILED` lines | added from the project by `symtable` | kept |
| Go | `go test ./...` | `--- FAIL`, `[build failed]` | `gopls imports` | `gofmt`, if the file was clean |
| TypeScript, JS | `npm test` (Node's runner, TAP) | `not ok` | kept | kept |
| Rust | `cargo test` | `... FAILED` | kept | kept |
| Java, Kotlin, Swift, make | detected | exit code | kept | kept |

The probe test that decides "already done" runs for Python and for Go (a
temporary `_test.go` in the package, removed afterwards). A run that fails
before any test reports, a broken build for example, counts as failing.

Test processes find the real toolchains (`GOPATH`, `GOCACHE`, `CARGO_HOME`,
`RUSTUP_HOME`, npm and Gradle caches) even though their `HOME` is a scratch
directory beside the worktree.

## The benchmark

`src/mimir/eval/corpus/tasks.yaml`: 20 tasks over one small multi-module
project (`corpus/projects/invoicing`), in 10 contrastive pairs. Bug fixes
with and without a failing test, a pasted traceback, behaviour changes that
break an old assertion, new functions, multi-file features, a rename, a
removal, and tasks that are already done.

Graded by hidden tests written into the worktree only after the agent
stops, plus diff checks. Every task has a reference solution; the corpus
self-test proves each one is solvable and that doing nothing fails.

```bash
mimir bench --mode procedure
mimir bench --mode loop --model qwen2.5:7b --out results.json
```

## Results

Measured 2026-10-29 and 30 on the laptop: `qwen3-coder:30b` and `qwen2.5:7b`.

| | procedure 30B | procedure 7B | free loop 30B | free loop 7B |
|---|---|---|---|---|
| main set, 20 tasks, 3 runs | 20, 20, 20 | 17, 17, 17 | 8, 8, 8 | 1, 1, 1 |
| main set, pair consistency | 1.0 | 0.7 | 0.1 | 0.0 |
| main set, seconds per run | ~160 | ~180 | ~600 | ~630 |
| held-out set 1, 10 tasks, 1 run | 8 | 4 | 4 | 1 |
| held-out set 2, 10 tasks, 1 run | 6 | 7 | 4 | 0 |

How to read it:

- The main set was used to build the procedure, so its numbers are an upper
  bound. The held-out sets are the honest ones.
- Each held-out set was written and committed before any model ran on it,
  and run once. After a set was run its failures were diagnosed and the
  generic causes fixed (locating by file name, missing imports, a probe
  that ignores the task's values, a failing probe not vetoing the decider,
  pasted duplicate definitions). A set is spent once it has been looked at;
  the next claim needs a third.
- On every set the procedure beats the free loop on the same model. On the
  held-out sets the 7B with the procedure matches or beats the 30B without
  it.
- The remaining failures are mostly the model: a misread requirement
  (whitespace-only lines as blank, a currency fallback), or no valid edit at
  all for a regex.

### Languages and the 7B models, 2026-11-01

All on the same procedure code, one run each unless noted.

| | 30B coder | 7B coder | 7B general | free loop 30B |
|---|---|---|---|---|
| Python main, 20 | 20 (x3) | 14, 15, 15 | 16 | 8 (x3) |
| Python held-out 1, 10 | 8 | 5 | 4 | 4 |
| Python held-out 2, 10 | 6 | 7 | 7 | 4 |
| Go, 10 | 9 | 6 | 5 | 7 |
| TypeScript, 8 | 7 | 7 | 7 | 3 |

- The procedure beats the free loop in every language.
- The coder 7B matches the general 7B on Python and beats it on Go, so it
  is the mini's model now (`deploy/mini`).
- Renames and removals are done by code in every language, in about a
  second, and passed in every run.
- What is left on these sets is the model: half of a two-part
  requirement, a function that does not exist in Go's standard library,
  a regex replacement that leaves a double dash.

The free loop also showed why it cannot be trusted with tests: it chose a
Rust test command in a Python repository and, with `HOME` set to the
worktree, installed a Rust toolchain into the change. Test processes now
get a home beside the worktree (`home_for`).

### Features and the final round, 2026-11-03

Feature benchmark (`mimir bench-build`, four features with hidden tests in
every repository they touch):

| | 30B coder | 7B coder |
|---|---|---|
| credit notes, three files | pass | fail |
| Go voiding, a field that breaks old tests | pass | pass |
| TypeScript coupons, a cross-module import | pass | pass |
| balance across two repositories | pass | pass |
| total | 4/4 | 3/4 |

The builder took the 30B from 1/4 to 4/4 over the day; every step of the
way was a bug in code, not the model (see docs/build.md).

Single-task coding on the 30B after all the builder's changes to the
procedure, to check nothing regressed: Python 19/20, held-out 8/10 and
7/10, Go 9/10, TypeScript 7/8, all within the run-to-run noise of the
earlier numbers.
