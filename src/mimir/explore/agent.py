"""One explorer: read-only commands on one area, and only the facts the code or output shows."""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mimir.explore import manual
from mimir.explore.shell import READ_TOOLS, Ran, Refused, parse, run, vet, wrapped
from mimir.investigate.run import CODE_TOKEN
from mimir.llm.base import GenerationOptions, LLMMessage, ModelError

STEPS = 6
KEPT_OUTPUTS = 3
OUTPUT_SHOWN = 3500
CLUSTER_TOOLS = frozenset(
    {"kubectl", "grep", "head", "tail", "wc", "sort", "uniq", "cut", "awk", "jq"}
)

EXPLORER_SYSTEM = """You explore one area of a code base to answer one question.

Each turn reply with JSON. To run a command:
{{"action": "run", "command": "<one command line>", "facts": []}}
When you know enough, or the budget is spent:
{{"action": "answer", "command": "", "facts": [{{"statement": "...", "path": "...", "line": N}}]}}
A fact is true of what you read and cites the file and line it rests on, as the output
numbers them. Name every function, type, field or constant in backticks, for example
`NewSyncCoordinator`; a fact without one cannot be checked. At most six facts, in the order
the flow runs.

{where}
Commands run without a shell: one command, or a pipeline joined by |, quoted as in bash or zsh.
Read-only tools only: {tools}. No ;, &&, >, $( ).
Output is cut at about {limit} characters, so narrow first: grep -n or git grep -n to find
lines, then sed -n 'a,bp' file to read them.
{machine}"""


@dataclass(slots=True)
class Fact:
    statement: str
    kind: str
    repo: str
    sha: str
    path: str
    line: int
    text: str = ""
    area: str = ""
    origin: str = "explorer"

    def cite(self) -> str:
        if self.kind in ("command", "cluster"):
            return f"`{self.path}`"
        if self.kind == "web":
            return self.path
        return f"{self.repo}:{self.path}:{self.line}@{self.sha[:9]}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "statement": self.statement,
            "kind": self.kind,
            "repo": self.repo,
            "sha": self.sha,
            "path": self.path,
            "line": self.line,
            "text": self.text,
            "area": self.area,
            "origin": self.origin,
        }


@dataclass(slots=True)
class Command:
    line: str
    code: int
    seconds: float
    refused: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "code": self.code,
            "seconds": self.seconds,
            "refused": self.refused,
        }


@dataclass(slots=True)
class SubRun:
    name: str
    facts: list[Fact] = field(default_factory=list)
    commands: list[Command] = field(default_factory=list)
    seconds: float = 0.0
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "facts": [f.as_dict() for f in self.facts],
            "commands": [c.as_dict() for c in self.commands],
            "seconds": self.seconds,
            "note": self.note,
        }


def _schema(final: bool) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["answer"] if final else ["run", "answer"]},
            "command": {"type": "string"},
            "facts": {
                "type": "array",
                "maxItems": 6,
                "items": {
                    "type": "object",
                    "properties": {
                        "statement": {"type": "string"},
                        "path": {"type": "string"},
                        "line": {"type": "integer"},
                    },
                    "required": ["statement", "path", "line"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["action", "command", "facts"],
        "additionalProperties": False,
    }


def flag_problem(line: str, cwd: Path, cache: Path | None) -> str:
    """A flag the installed command does not have, with what its documentation says instead."""
    try:
        stages = [part for stage in parse(line, cwd).stages for part in wrapped(stage)]
    except Refused:
        return ""
    for stage in stages:
        binary = stage[0].rsplit("/", 1)[-1]
        sub = manual.subcommand(stage)
        text = manual.help_text(binary, sub, cache)
        unknown = manual.unknown_flags(stage, text)
        if unknown:
            name = f"{binary} {sub}".strip()
            shown = manual.excerpt(text, unknown) or manual.synopsis(text)
            return (
                f"{name} on this machine has no {', '.join(unknown)}. Its documentation:\n{shown}"
            )
    return ""


def clean_path(path: str) -> str:
    path = path.strip().strip("`")
    if ":" in path and not path.startswith(("/", ".")):
        head, _, rest = path.partition(":")
        if (
            "/" in head
            or head in ("HEAD", "main", "master")
            or re.fullmatch(r"[0-9a-f]{7,40}", head)
        ):
            path = rest
    return path.removeprefix("./").split(":")[0]


OUTPUT_LINE = re.compile(
    r"^(?:[\w./-]+:)?(?P<path>[\w./-]+\.\w+)[:-](?P<line>\d+)[:-]|^(?P<bare>\d+)[:-]"
)


LITERAL = re.compile(r"'([^'\s]{3,})'|\"([^\"\s]{3,})\"|(?<![\w`])(/[\w{}:.-]+(?:/[\w{}:.-]*)+)")


def names_in(statement: str) -> list[str]:
    """What a fact names in code: backticked or code-shaped identifiers, quoted literals, paths."""
    names = [(a or b).split("(")[0].split(".")[-1] for a, b in CODE_TOKEN.findall(statement)]
    names += [a or b or c for a, b, c in LITERAL.findall(statement)]
    return [n for n in dict.fromkeys(names) if len(n) >= 3]


def shows(names: list[str], lines: list[str], line: int) -> bool:
    window = "\n".join(lines[max(0, line - 3) : line + 2])
    return any(name in window for name in names)


def _at(
    root: Path, path: str, line: int, statement: str, spread: int = 5
) -> tuple[int, str] | None:
    target = (root / path).resolve() if path else None
    if not target or not target.is_file() or root.resolve() not in target.parents:
        return None
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    names = names_in(statement)
    for near in [line, *(n for o in range(1, spread + 1) for n in (line - o, line + o))]:
        if 1 <= near <= len(lines) and shows(names, lines, near):
            exact = [
                n
                for n in sorted(range(near - 2, near + 3), key=lambda n: abs(n - near))
                if 1 <= n <= len(lines) and any(name in lines[n - 1] for name in names)
            ]
            chosen = exact[0] if exact else near
            return chosen, lines[chosen - 1].strip()[:200]
    return None


def _single_file(ran: Ran) -> str:
    files = [a for s in ran.stages for a in s[1:] if not a.startswith("-") and "." in Path(a).name]
    return files[-1] if len(set(files)) == 1 else ""


def ground(
    fact: dict[str, Any], root: Path, repo: str, sha: str, outputs: list[Ran], area: str
) -> Fact | None:
    """Code if the cited line shows it, or a line in the output that names a file shows it."""
    statement = str(fact.get("statement", "")).strip()
    if not statement:
        return None
    path = clean_path(str(fact.get("path", "")))
    line = int(fact.get("line") or 0)
    found = _at(root, path, line, statement)
    if found:
        return Fact(statement, "code", repo, sha, path, found[0], found[1], area)
    names = names_in(statement)
    for ran in outputs:
        if not names or not any(n in ran.output for n in names):
            continue
        for row in ran.output.splitlines():
            if not any(n in row for n in names):
                continue
            match = OUTPUT_LINE.match(row)
            if not match:
                continue
            cited = match.group("path") or _single_file(ran)
            number = int(match.group("line") or match.group("bare"))
            found = _at(root, clean_path(cited), number, statement, spread=0) if cited else None
            if found:
                return Fact(
                    statement, "code", repo, sha, clean_path(cited), found[0], found[1], area
                )
        kind = "cluster" if ran.stages and ran.stages[0][0] == "kubectl" else "command"
        return Fact(statement, kind, repo, sha, ran.line, 0, "", area)
    return Fact(statement, "model", repo, sha, path, line, "", area)


def _compact(messages: list[LLMMessage]) -> list[LLMMessage]:
    outputs = [i for i, m in enumerate(messages) if m.role == "user" and m.content.startswith("$ ")]
    for index in outputs[:-KEPT_OUTPUTS]:
        first = messages[index].content.split("\n", 1)[0]
        messages[index] = LLMMessage.user(f"{first}\n(output shown earlier)")
    return messages


async def explore_area(
    router: Any,
    question: str,
    name: str,
    brief: str,
    root: Path,
    repo: str,
    sha: str,
    *,
    roots: list[Path] | None = None,
    tools: frozenset[str] = READ_TOOLS,
    machine_notes: str = "",
    cache: Path | None = None,
    steps: int = STEPS,
) -> SubRun:
    """A sub-agent with its own budget: commands until it can answer, then checked facts."""
    started = time.time()
    result = SubRun(name)
    where = (
        f"Commands run in a copy of {repo} at commit {sha[:12]}, so plain grep, sed and cat read "
        f"exactly that commit."
        if tools is not CLUSTER_TOOLS
        else "Commands read the live cluster."
    )
    system = EXPLORER_SYSTEM.format(
        where=where, tools=", ".join(sorted(tools)), limit=OUTPUT_SHOWN, machine=machine_notes
    )
    messages = [
        LLMMessage.system(system),
        LLMMessage.user(f"Question: {question}\n\n{brief}\n\nBudget: {steps} commands."),
    ]
    outputs: list[Ran] = []
    seen: set[str] = set()
    facts: list[dict[str, Any]] = []
    for step in range(steps + 1):
        final = step == steps
        try:
            response = await router.chat(
                _compact(messages),
                options=GenerationOptions(
                    temperature=0.0,
                    max_tokens=900,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {"name": "step", "schema": _schema(final)},
                    },
                ),
                purpose="explore:step",
            )
            reply = json.loads(response.content or "{}")
        except (ModelError, ValueError):
            result.note = "the model did not answer"
            break
        messages.append(LLMMessage.assistant(json.dumps(reply)))
        if reply.get("action") != "run" or final:
            facts = list(reply.get("facts") or [])
            break
        line = str(reply.get("command", "")).strip()
        if not line or line in seen:
            messages.append(
                LLMMessage.user(
                    "That command already ran; its output is above. Run a different one or answer."
                )
            )
            continue
        seen.add(line)
        try:
            await asyncio.to_thread(vet, line, root, roots or [root], tools)
        except Refused as exc:
            result.commands.append(Command(line, 2, 0.0, str(exc)))
            messages.append(LLMMessage.user(f"$ {line}\nRefused: {exc}"))
            continue
        problem = flag_problem(line, root, cache)
        if problem:
            result.commands.append(Command(line, 2, 0.0, problem.split(".")[0]))
            messages.append(LLMMessage.user(f"$ {line}\nRefused: {problem}"))
            continue
        try:
            ran = await asyncio.to_thread(
                run, line, root, roots or [root], tools=tools, numbered=True
            )
        except Refused as exc:
            result.commands.append(Command(line, 2, 0.0, str(exc)))
            messages.append(LLMMessage.user(f"$ {line}\nRefused: {exc}"))
            continue
        outputs.append(ran)
        result.commands.append(Command(line, ran.code, ran.seconds))
        left = steps - step - 1
        messages.append(
            LLMMessage.user(
                f"$ {line}\n{ran.render(OUTPUT_SHOWN)}\n\n"
                f"({left} command{'s' if left != 1 else ''} left)"
            )
        )
    for fact in facts[:6]:
        grounded_fact = ground(fact, root, repo, sha, outputs, name)
        if grounded_fact is not None:
            result.facts.append(grounded_fact)
    result.seconds = round(time.time() - started, 1)
    return result


__all__ = [
    "CLUSTER_TOOLS",
    "Command",
    "Fact",
    "SubRun",
    "clean_path",
    "explore_area",
    "flag_problem",
    "ground",
]
