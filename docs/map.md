# Mapping how something works

`mimir map "<question>"` (or `/map` in the terminal, any "how does X work",
"walk me through" or "end to end" question in Warp, or the MCP tool
`map_flow`) answers how something works across your repositories the way an
engineer finds out: find where it lives, see who calls in, read the code with
`grep`, `sed` and `git`, check the live cluster or the vendor's documentation
when the question needs it, and cite every line.

```
scope       the repositories the question names, or where its words occur
fetch       the remote is fetched when its last fetch is more than six hours old
snapshot    a detached copy at origin's commit; your checkout is never touched
map         by code: files whose path or contents carry the concept, what they
            define, who calls in from outside, each area given a role
gates       cluster and web: rules on the question's shape, then Kev
explorers   one sub-agent per area in parallel, each with its own budget of
            read-only commands; a cluster explorer and a web reader when gated in
enough      another round when the flow passes through an area nobody read
report      the flow in order, every fact cited at a commit; the model writes
            only the summary on top
```

Source: `src/mimir/explore/`.

## Commands, and what stops them

An explorer writes ordinary command lines, quoted as in bash or zsh, and one
pipeline joined by `|`. Nothing runs through a shell: MIMIR tokenizes the line
itself (quotes, escapes, `$VAR`, `~`, globs), so `;`, `&&`, `>`, `$( )`,
backticks and zsh's `=( )` never reach one. Every stage is then checked:

- the tool is one of the read-only set (`git grep/show/log/diff/blame`, `grep`,
  `rg`, `sed`, `awk`, `find`, `head`, `tail`, `wc`, `sort`, `cut`, `ls`, `jq`,
  `kubectl get/describe/logs/events`, and a few more);
- the safety classifier says it only reads. `sed -i`, a `sed` script with `w`
  or `e`, `find -delete` or `-exec`, an `awk` program that writes or runs a
  command, `git pull`, `git restore`, `curl -X POST`, `wget`, and `env` or
  `xargs` wrapping a write are all writes, here and everywhere else in MIMIR;
- it does not follow forever (`tail -f`, `kubectl logs -f`, `-w`);
- every file it names is inside the repositories being read, and secret
  contents are never printed.

`grep` and `git grep` get `-n` added, and a lone `sed -n 'a,bp'`, `cat` or
`head` has its output numbered, so a fact can always cite its line.

## Each command's own documentation

Before a command runs, every flag is checked against the installed
command's own `man` page and `--help` (for `git` and `kubectl`, the
subcommand's). The text is cached per binary, keyed by its path, size and
modification time, so it refreshes when a tool is upgraded. A flag the
command does not have is refused with what its documentation says instead.
This is what catches the macOS differences: BSD `grep` has no `-P`, BSD `sed`
needs `-E` and has no `\b`, and git grep's `-E` has no `\b` either.

The explorer's instructions say which tools here are BSD and which GNU, the
shell and its version, and the git and kubectl versions. For a command that
is not installed, or a Linux target, the upstream pages are known:
man7.org's Linux man-pages, the GNU manuals, git-scm.com, kubernetes.io,
helm.sh and the zsh manual.

## Facts

An explorer answers with facts that cite a file and line. A fact is kept as
code evidence only if a name it puts in backticks is on or beside that line;
the citation moves to the exact line that holds the name. A fact that rests
on a command's output is traced back to the `path:line` in that output and
checked there. Anything else is listed under "Not verified". A web fact is
kept only if its quote is on the page word for word.

## The gates

| gate | yes by rule | no by rule | otherwise |
|---|---|---|---|
| cluster | live words (pods, logs, restarts, deployed, in prod) or a time (currently, right now, last hour, yesterday, is it failing) | it asks how the code works | Kev |
| web | docs, documentation, official, or "does Meta say" | it asks how the code works, or about the running service | Kev |
| another round | an unread area on the flow path mentions the concept | every area read | Kev |

Kev's answer is used only above `decisions.min_probability` and
`min_margin`; below them the gate stays closed and the report says so.
Every decision is listed in the report with how it was made.

## Measured

`mimir bench-map`: seven how-it-works questions over messaging-whatsapp (Go),
messaging-ait-detection (Python), messaging-backoffice (JS and TypeScript),
messaging-ai-agents and MIMIR itself, each with the files and names a right
answer must cite, checked by hand with `git grep` at origin before any run.
One question avoids the code's own word ("what it already processed" for a
checkpoint repository). Plus twelve gate pairs, and twelve held-out pairs
written and committed before the gate rules changed.

Three runs per model, identical each time:

| | qwen3-coder:30b (laptop) | qwen2.5-coder:7b (mini) |
|---|---|---|
| questions that reached every fact | 7/7 | 5/7 |
| facts reached | 20/20 | 18/20 |
| of those, by the map alone (no model) | 14 | 14 |
| of those, by the explorers | 16 | 7 |
| facts the explorers could not ground | 11% | 6% |
| commands refused before running | 12 of 219 | 0 of 217 |
| gate pairs fully right | 6/6 | 5/6 |
| held-out gate pairs fully right | 6/6 | 6/6 |
| minutes for all seven | 8.6 | 9.0 |

The map alone, with no model at all, reaches 14 of the 20 facts: the
junctions are established by code. The explorers add the rest: the 30B
reaches the two facts the map cannot (a constant, and the checkpoint
repository behind a question that never says "checkpoint"); the 7B misses
those two. The 7B's one gate miss is a question no rule covers ("what rate
limits does the DuckDuckGo search API impose"), which it decided needs the
cluster; that is the decision Kev exists for, and on the laptop no Kev was
running, so the model under test made it.

How the score moved while building it, so the numbers are not read as a
first try: 17/20 with explorers only; 12 to 14/20 after the map grew without
telling explorers where to look first; 18/20 three times once the map stated
its junctions as facts; 20/20 three times once names carrying the concept
came first and every call the map found became a fact. The held-out gate
pairs were committed before the gate rules changed.
