# The operator profile

MIMIR starts by reading what you have already told your other agents, so it
can continue where you left off instead of starting cold.

## What the sweep reads

| source | where |
|---|---|
| memory files | `~/.claude/projects/*/memory/*.md`, `~/.codex/projects/*/memory/*.md` |
| global instructions | `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md` |
| project instructions | `CLAUDE.md`, `AGENTS.md` or `MIMIR.md` in every directory a session ran in |
| sessions | Claude Code transcripts, Codex sessions |
| shell history | `~/.zsh_history`, `~/.bash_history` |

The first sweep reads everything, about 40 seconds on this laptop for 683
sources. Later sweeps read only what changed: an unchanged file is skipped
by size and modification time, and a session transcript is read from where
the last sweep stopped. A sweep at startup typically takes under a second.

## What it keeps

Facts per source, not transcripts: the session's directory, branch and
title, the requests you typed, the commands that ran, the files edited, and
each memory file's name, description, type and open threads. Every string
passes through secret redaction before it is stored, including MIMIR's own
API keys and "creds user/password" prose.

Everything lives in `~/.mimir/profile/`: one facts file per source,
`profile.json`, and a readable `profile.md`. Nothing leaves the machine.
Set `knowledge.sweep: false` to turn it off.

## What it computes

- **How you work**: feedback and user memories, and the bold rules from your
  instruction files.
- **Per project**: when you were last there, the last session's title, your
  most recent requests, open threads from that project's memory, the files
  you edit most, and the commands you run there. Read-only commands
  (`sed`, `grep`, `ls` and the like) are left out of that list.
- **Commands**: the shapes you use most, each with its shortest real example.

## Where it is used

- The terminal prints what it read at startup and the last thing you asked
  in this directory. `/continue` shows the full picture, `/profile` the
  whole profile, `/sweep` reads again.
- Every coding and ops session gets the project's instruction file and a
  brief of the profile for that repository in its system prompt.
- `/v1` adds the brief to every model-written answer. "Where were we",
  "what was I working on" and "catch me up" are a question kind of their
  own, answered from the profile with no model call.
- `mimir sweep` and `mimir profile --continue` do the same from the shell.

## Installed skills

The skills you installed for Claude Code, its plugins and Codex are indexed
at startup (`SKILL.md`, same format MIMIR uses). A skill joins a turn when
the message names it (`/pptx make a deck`, "use the claude-md-improver"),
names a file type a skill is for, or covers most of a hyphenated skill
name's words. Otherwise it stays out of the prompt.

## The terminal as a daily driver

Inside a git checkout, a change request typed at the main prompt ("fix the
failing VAT test", "rename X to Y") opens a task worktree for that checkout
and runs the coding procedure, without `/code` first. Cluster requests stay
with the ops path.
