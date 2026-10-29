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
