# Investigation

A request, a ticket or a question is checked against the code the way an
engineer does it: what does the request assume, what does the code actually
have, where is it, how sure are we. Code decides every finding. Models only
add checks to the plan, read code spans, and write the summary.

```
plan      rules turn the request into typed checks; the model may add more
scope     the repositories named, where they moved (and the sub-path there),
          or the ones where the request's names actually occur
checks    every check runs in parallel, by code, at origin/main or the given ref
readers   reader agents in parallel, one per strong finding, each reading one span
recall    memory notes on the same names, shown but never trusted
report    computed from the claims; the model writes three sentences on top
```

Source: `src/mimir/investigate/`. Entry points: `mimir dig "<request>"`,
`/v1` (question kind `investigate`: a ticket ID, "investigate", "look into",
"check whether", or a long ticket-style request), and `mimir bench-dig`.

## Never touches a working tree

Everything is read with `git show`, `git grep` and `git ls-tree` at a
commit: the default branch of `origin` unless a ref is given. `--fetch`
updates the remote-tracking refs first. The checkout, its branch and any
local changes are left exactly as they were; a test proves it on a dirty
tree.

## The checks

A closed set, so the model can only pick from it:

| check | subject | reads |
|---|---|---|
| symbol | a name | definitions by tree-sitter, uses; falls back to where the string appears |
| field | `Type.field` | the type's body |
| literal | an exact string | every hit, sorted into code, test, contract, schema, config, docs |
| index | `table` or `table:col1,col2` | `CREATE INDEX`, alembic `create_index`, `UNIQUE (...)` |
| config | a setting | configuration files |
| dependency | a package | manifests |
| pattern | concept words | the closest existing code to reuse |
| repo | a repository | README: live, deprecated, moved to where |
| history | a file | recent commits |

An index question is answered precisely: covered, served by the leading
column and filtered inside the index, served by the leading column and
filtered on the rows, or absent.

## Claims and certainty

Every result is a claim with sources. A source has a kind (code, test,
contract, schema, config, manifest, docs, history, repo) and a commit.
**Proven** means two independent kinds agree, **likely** one, **unverified**
none. A reader agent's fact counts as code evidence only if the names it
uses are on or beside the line it cites; otherwise it is the model's word.
A memory note is never evidence; it is listed so a stale note (one that
points at a repository that has moved) is visible.

## The report

- **Read at**: each repository, its ref and commit, and whether it moved.
- **Findings**: what holds or differs, cited `repo:path:line@commit`.
- **Contradicts the request**: what the request assumes that is absent or different.
- **Existing patterns to reuse**.
- **Questions for the owner**: generated from the contradictions and moved repositories.
- **Still unverified**.

## Measured

`mimir bench-dig`: ten questions over the corpus projects, each project its
own repository, one of them deprecated and moved. Graded by the claims a
correct investigation must establish, with the file they must cite.

| | result | seconds per case |
|---|---|---|
| rules only, no model | 10/10 | 0 to 2 |
| qwen3-coder:30b | 10/10 | 5 to 9 |
| qwen2.5-coder:7b | 10/10 | 3 to 6 |

The cases were written alongside the rules, so this is an upper bound; the
honest number needs a fresh set and real tickets.

On the real messaging repositories, an MSG-2576-style ticket ran in about
eleven seconds: it found `messaging-outbound` deprecated and moved to
`messaging-monorepo/services/messaging-outbound`, the route at
`setup.py:102`, the three `number_blocks` indexes from the schema file, and
that `filter[to]` and `block_id` do not exist in production code.

### Your own repositories

`mimir bench-dig --real`: eleven questions over messaging-ai-agents, mimir,
messaging-whatsapp, messaging-outbound and messaging-monorepo, each expected
fact checked by hand with `git grep` at origin before MIMIR ran: 10/11 with
no model at all, each in under half a second. The miss was a bug in reading
the question (possessive apostrophes treated as quotes), since fixed, so
this set is now spent.
