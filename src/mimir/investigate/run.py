"""The investigation: plan, checks in parallel, reader agents in parallel, claims merged, report."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mimir.agent.syntax import definitions, language_of
from mimir.investigate.checks import CheckSpec, run_check
from mimir.investigate.claims import Claim, Investigation, Source
from mimir.investigate.gitread import fetch as git_fetch
from mimir.investigate.gitread import show
from mimir.investigate.plan import merge, model_checks, rule_checks, scope
from mimir.investigate.repos import Repo
from mimir.knowledge.agent_memory import discover_memory_files
from mimir.llm.base import GenerationOptions, LLMMessage, ModelError
from mimir.redaction import redact

READERS = 4
SPAN_LINES = 80
CODE_TOKEN = re.compile(r"`([^`]+)`|\b([A-Za-z_]\w*(?:_\w+)+|[a-z]+[A-Z]\w*|[A-Z][a-z]+[A-Z]\w*)\b")

READER_SYSTEM = """You read one piece of code to answer one question about it.

Reply with JSON: {"facts": [{"statement": "...", "line": N}]}. Each statement
is true of the code shown, names the identifier it is about in backticks,
and gives the line number it rests on, as numbered in the code. At most four
facts. Say nothing the code does not show."""

OVERVIEW_SYSTEM = """You summarise an investigation for an engineer in three sentences.

Use only the findings listed. Say what exists, what the request assumes that
does not, and what to decide next. No new facts, no file names that are not
in the findings."""


def _schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "facts": {
                "type": "array",
                "maxItems": 4,
                "items": {
                    "type": "object",
                    "properties": {"statement": {"type": "string"}, "line": {"type": "integer"}},
                    "required": ["statement", "line"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["facts"],
        "additionalProperties": False,
    }


def _span(text: str, path: str, line: int) -> tuple[int, int]:
    language = language_of(path)
    if language:
        around = [d for d in definitions(text, language) if d.start <= line <= d.end]
        if around:
            inner = min(around, key=lambda d: d.end - d.start)
            if inner.end - inner.start <= SPAN_LINES * 2:
                return inner.start, inner.end
    return max(1, line - SPAN_LINES // 2), line + SPAN_LINES // 2


def grounded(statement: str, lines: list[str], line: int, start: int) -> bool:
    """A reader's fact is code evidence only if the names it uses are on or beside its line."""
    tokens = [a or b for a, b in CODE_TOKEN.findall(statement)]
    if not tokens or not start <= line < start + len(lines):
        return False
    window = "\n".join(lines[max(0, line - start - 2) : line - start + 3])
    return any(token.split("(")[0].split(".")[-1] in window for token in tokens)


async def read_code(router: Any, question: str, repo: Repo, source: Source) -> list[Claim]:
    """One reader agent: one question, one span of code, facts that cite their line."""
    text = show(repo.ref, source.path) or ""
    if not text:
        return []
    start, end = _span(text, source.path, source.line or 1)
    lines = text.splitlines()[start - 1 : end]
    numbered = "\n".join(f"{start + i:5d}  {line}" for i, line in enumerate(lines))
    try:
        response = await router.chat(
            [
                LLMMessage.system(READER_SYSTEM),
                LLMMessage.user(f"Question: {question}\n\nFile {source.path}:\n{numbered}"),
            ],
            options=GenerationOptions(
                temperature=0.0,
                max_tokens=700,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "facts", "schema": _schema()},
                },
            ),
            purpose="investigate:read",
        )
        facts = json.loads(response.content or "{}").get("facts", [])
    except (ModelError, ValueError):
        return []
    claims = []
    for fact in facts:
        statement, line = str(fact.get("statement", "")).strip(), int(fact.get("line") or 0)
        if not statement:
            continue
        kind = "code" if grounded(statement, lines, line, start) else "model"
        cited = Source(
            kind,
            repo.name,
            repo.ref.sha,
            source.path,
            line,
            lines[line - start].strip()[:200] if start <= line < start + len(lines) else "",
        )
        claims.append(Claim(statement, "holds", statement, "read", [cited]))
    return claims


def recall(specs: list[CheckSpec], repos: list[Repo], home: Path | None = None) -> list[Claim]:
    """What memory says about the same names: shown, never trusted until a check agrees."""
    words = [s.subject for s in specs if s.type in ("symbol", "literal") and len(s.subject) > 4]
    if not words:
        return []
    claims = []
    for path in discover_memory_files(home):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if any(w in line for w in words) and len(claims) < 4:
                note = redact(line.strip().lstrip("-* "))[:220]
                stale = [r.name for r in repos if r.deprecated and r.name in line]
                detail = f"memory says: {note}" + (
                    f" (it points at {', '.join(stale)}, which has moved)" if stale else ""
                )
                claims.append(
                    Claim(
                        f"a note in {path.name}",
                        "unknown",
                        detail,
                        "memory",
                        [Source("memory", path.parent.parent.name, "", path.name, number)],
                    )
                )
    return claims


async def overview(router: Any, investigation: Investigation) -> str:
    lines = [f"- [{c.verdict}] {c.detail}" for c in investigation.claims if c.check != "memory"][
        :30
    ]
    if not lines:
        return ""
    try:
        response = await router.chat(
            [
                LLMMessage.system(OVERVIEW_SYSTEM),
                LLMMessage.user(
                    f"Request: {investigation.question[:2000]}\n\nFindings:\n" + "\n".join(lines)
                ),
            ],
            options=GenerationOptions(temperature=0.0, max_tokens=300),
            purpose="investigate:overview",
        )
    except ModelError:
        return ""
    return (response.content or "").strip()


async def investigate(
    question: str,
    known: dict[str, Path],
    *,
    router: Any = None,
    fetch: bool = False,
    readers: int = READERS,
    listener: Callable[[dict[str, Any]], None] | None = None,
    memory_home: Path | None = None,
) -> Investigation:
    """The whole investigation. Code decides every step; models plan, read and summarise."""
    result = Investigation(question)

    def stage(name: str, started: float, **detail: Any) -> None:
        entry = {"stage": name, "seconds": round(time.time() - started, 1), **detail}
        result.stages.append(entry)
        if listener is not None:
            listener(entry)

    started = time.time()
    specs = rule_checks(question, list(known))
    if router is not None:
        specs = merge(specs + await model_checks(router, question))
    stage("plan", started, checks=[f"{s.type}:{s.subject}" for s in specs])

    started = time.time()
    repos = await asyncio.to_thread(scope, question, known, specs)
    if fetch:
        await asyncio.gather(*(asyncio.to_thread(git_fetch, r.root) for r in repos))
    result.repos = [r.as_dict() for r in repos]
    stage("scope", started, repos=[f"{r.name}/{r.subpath}" if r.subpath else r.name for r in repos])
    if not repos:
        result.claims = [
            Claim(
                "where this lives",
                "unknown",
                "no repository on this machine mentions what the request names",
                "scope",
            )
        ]
        return result

    started = time.time()
    live = [r for r in repos if not (r.deprecated and any(o.name == r.moved_to for o in repos))]
    claims = list(
        await asyncio.gather(
            *(
                asyncio.to_thread(run_check, repos if spec.type == "repo" else live, spec)
                for spec in specs
            )
        )
    )
    stage(
        "checks",
        started,
        ran=len(claims),
        holds=sum(c.verdict == "holds" for c in claims),
        absent=sum(c.verdict == "absent" for c in claims),
    )

    if router is not None and readers:
        started = time.time()
        worth = sorted(
            (
                c
                for c in claims
                if c.verdict == "holds"
                and c.check in ("symbol", "literal", "field")
                and any(s.kind == "code" for s in c.sources)
            ),
            key=lambda c: (not c.assumed, c.check != "symbol"),
        )[:readers]
        by_name = {r.name: r for r in live}
        jobs = []
        for claim in worth:
            source = next(s for s in claim.sources if s.kind == "code")
            if source.repo in by_name:
                jobs.append(
                    read_code(
                        router,
                        f"{question[:1500]}\n\nFocus: {claim.detail}",
                        by_name[source.repo],
                        source,
                    )
                )
        read = [c for group in await asyncio.gather(*jobs) for c in group]
        claims += read
        stage(
            "read",
            started,
            readers=len(jobs),
            facts=len(read),
            grounded=sum(c.kinds == {"code"} for c in read),
        )

    claims += recall(specs, repos, memory_home)
    result.claims = claims
    if router is not None:
        started = time.time()
        result.overview = await overview(router, result)
        stage("overview", started)
    return result


__all__ = ["grounded", "investigate", "read_code", "recall"]
