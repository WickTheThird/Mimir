"""From a request to the repositories to read and the checks to run, rules first."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from mimir.agent.procedure import identifiers, written_as_code
from mimir.investigate.checks import CHECKS, CheckSpec
from mimir.investigate.gitread import grep, ls_files
from mimir.investigate.repos import Repo, describe, mentioned
from mimir.llm.base import GenerationOptions, LLMMessage, ModelError

MAX_SCOPE = 4
MAX_CHECKS = 18
ASSUMING = re.compile(
    r"(?i)\b(existing|current|canonical|reuse|re-use|already|assumed?|the same)\b"
)
PARAM = re.compile(r"\b\w+\[\w+\](?:\[\w+\])?")
ROUTE = re.compile(r"(?<![\w.])/(?:[\w{}.:-]+/)+[\w{}.:-]+|(?<![\w.])/v\d+/[\w{}.:-]+")
TABLE = re.compile(r"(?i)`?([a-z][a-z0-9_]{2,})`?\s+table\b|\btable\s+`?([a-z][a-z0-9_]{2,})`?")
COLUMNS = re.compile(r"\(([a-z_]+(?:\s*,\s*[a-z_]+)+)\)|\b([a-z_]+(?:\s*\+\s*[a-z_]+)+)\b")
FIELD = re.compile(r"\b([A-Z]\w+)\.([A-Za-z_]\w*)\b")
PATHLIKE = re.compile(r"(?<![\w/.-])([\w/.-]+\.(?:py|go|ts|tsx|js|rs|java|kt|rb|sql|ya?ml|json))\b")
CONCEPTS = (
    "export",
    "job",
    "queue",
    "worker",
    "background",
    "cron",
    "storage",
    "bucket",
    "s3",
    "upload",
    "cursor",
    "stream",
    "csv",
    "pagination",
    "paginate",
    "rate limit",
    "cache",
    "retry",
    "webhook",
    "lock",
    "migration",
    "feature flag",
    "setting",
)
SUBPATH_HOMES = ("services", "apps", "libs", "packages", "cmd", "projects", "")

PLAN_SYSTEM = """You turn an engineering request into checks against the code.

List what the request assumes exists or works a certain way, and what must be
looked up to answer it. Each check has a type from the given list and a
subject: a name, Type.field, an exact string, table or table:col1,col2, a
setting, a package, comma-separated concept words, a repository, or a file.
Mark assumed true when the request takes it for granted. At most ten checks.
Reply with JSON only."""


def _schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "checks": {
                "type": "array",
                "maxItems": 10,
                "items": {
                    "type": "object",
                    "properties": {
                        "type": {"type": "string", "enum": list(CHECKS)},
                        "subject": {"type": "string"},
                        "assumed": {"type": "boolean"},
                    },
                    "required": ["type", "subject", "assumed"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["checks"],
        "additionalProperties": False,
    }


def _assumed(question: str, start: int) -> bool:
    """Whether the sentence holding this name takes it for granted."""
    begin = max(question.rfind(mark, 0, start) for mark in (". ", "; ", "! ", "? ", "\n")) + 1
    ends = [i for mark in (". ", "; ", "! ", "? ", "\n") if (i := question.find(mark, start)) >= 0]
    return bool(ASSUMING.search(question[begin : min(ends) if ends else len(question)]))


def rule_checks(question: str, repo_names: list[str]) -> list[CheckSpec]:
    specs: list[CheckSpec] = []
    for name in mentioned(question, repo_names):
        specs.append(CheckSpec("repo", name, why="named in the request"))
    for match in FIELD.finditer(question):
        specs.append(
            CheckSpec(
                "field",
                f"{match.group(1)}.{match.group(2)}",
                assumed=_assumed(question, match.start()),
            )
        )
    for match in PARAM.finditer(question):
        specs.append(
            CheckSpec("literal", match.group(0), assumed=_assumed(question, match.start()))
        )
    for match in ROUTE.finditer(question):
        specs.append(
            CheckSpec(
                "literal", match.group(0).rstrip(".,"), assumed=_assumed(question, match.start())
            )
        )
    for match in TABLE.finditer(question):
        table = match.group(1) or match.group(2)
        nearby = COLUMNS.search(question[match.end() : match.end() + 120])
        columns = ""
        if nearby:
            columns = re.sub(r"\s*[+,]\s*", ",", (nearby.group(1) or nearby.group(2)))
        specs.append(
            CheckSpec(
                "index",
                f"{table}:{columns}" if columns else table,
                assumed=_assumed(question, match.start()),
            )
        )
    for match in PATHLIKE.finditer(question):
        specs.append(CheckSpec("history", match.group(1)))
    taken = {s.subject.split(".")[0] for s in specs}
    for word in identifiers(question):
        if word in taken or word.lower() in (n.lower() for n in repo_names):
            continue
        if written_as_code(question, word) or any(c.isupper() for c in word[1:]):
            position = question.find(word)
            specs.append(CheckSpec("symbol", word, assumed=_assumed(question, position)))
    concepts = [c for c in CONCEPTS if re.search(rf"(?i)\b{re.escape(c)}s?\b", question)]
    if concepts:
        specs.append(CheckSpec("pattern", ",".join(concepts[:5]), why="precedents to reuse"))
    return specs


async def model_checks(router: Any, question: str) -> list[CheckSpec]:
    listing = "\n".join(f"- {name}: {text}" for name, (_, text) in CHECKS.items())
    try:
        response = await router.chat(
            [
                LLMMessage.system(PLAN_SYSTEM),
                LLMMessage.user(f"Check types:\n{listing}\n\nRequest:\n{question[:6000]}"),
            ],
            options=GenerationOptions(
                temperature=0.0,
                max_tokens=900,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "checks", "schema": _schema()},
                },
            ),
            purpose="investigate:plan",
        )
        payload = json.loads(response.content or "{}")
    except (ModelError, ValueError):
        return []
    specs = []
    for item in payload.get("checks", []):
        kind, subject = str(item.get("type", "")), str(item.get("subject", "")).strip()
        if kind == "symbol" and re.fullmatch(r"[a-z]+", subject):
            kind = "pattern"
        if kind in CHECKS and valid_subject(kind, subject):
            specs.append(CheckSpec(kind, subject, assumed=bool(item.get("assumed")), why="planned"))
    return specs


def valid_subject(kind: str, subject: str) -> bool:
    if not subject or len(subject) > 160:
        return False
    if kind == "symbol":
        looks_like_code = "_" in subject or "." in subject or any(c.isupper() for c in subject)
        return (
            bool(re.fullmatch(r"[A-Za-z_][\w.]*", subject))
            and len(subject) >= 3
            and looks_like_code
        )
    if kind == "field":
        container = subject.split(".")[0]
        typed = any(c.isupper() for c in container)
        return typed and bool(re.fullmatch(r"[A-Za-z_]\w*\.[\w\[\]]+", subject))
    if kind == "index":
        return bool(re.fullmatch(r"[\w.]+(:[\w, ]+)?", subject))
    return True


def merge(specs: list[CheckSpec]) -> list[CheckSpec]:
    seen: dict[tuple[str, str], CheckSpec] = {}
    for spec in specs:
        key = (spec.type, spec.subject.lower())
        if key in seen:
            if spec.assumed and not seen[key].assumed:
                seen[key] = CheckSpec(spec.type, spec.subject, spec.detail, True, spec.why)
            continue
        seen[key] = spec
    return list(seen.values())[:MAX_CHECKS]


def _subpath(repo: Repo, old_name: str) -> str:
    files = ls_files(repo.ref)
    for home in SUBPATH_HOMES:
        prefix = f"{home}/{old_name}/" if home else f"{old_name}/"
        if any(f.startswith(prefix) for f in files):
            return prefix.rstrip("/")
    return ""


def scope(question: str, known: dict[str, Path], specs: list[CheckSpec]) -> list[Repo]:
    """The repositories to read: the ones named, where they moved, or where the names live."""
    named = [s.subject for s in specs if s.type == "repo" and s.subject in known]
    chosen: list[Repo] = []
    for name in named:
        repo = describe(name, known[name])
        chosen.append(repo)
        target = repo.moved_to if repo.moved_to in known else ""
        if repo.deprecated and target:
            moved = describe(target, known[target])
            moved.subpath = _subpath(moved, name)
            chosen.insert(0, moved)
    if chosen:
        return chosen[:MAX_SCOPE]
    words = [
        s.subject.split(".")[0] if s.type == "field" else s.subject
        for s in specs
        if s.type in ("symbol", "literal", "field")
    ][:3]
    if not words:
        return []

    def hits(item: tuple[str, Path]) -> tuple[str, Path, int]:
        name, root = item
        try:
            repo = describe(name, root)
        except OSError:
            return name, root, 0
        total = sum(
            len(grep(repo.ref, w, fixed=True, word=w.isidentifier(), limit=50)) for w in words
        )
        return name, root, total

    with ThreadPoolExecutor(max_workers=8) as pool:
        ranked = sorted(pool.map(hits, known.items()), key=lambda item: -item[2])
    return [describe(name, root) for name, root, n in ranked[:MAX_SCOPE] if n > 0]


__all__ = ["merge", "model_checks", "rule_checks", "scope", "valid_subject"]
