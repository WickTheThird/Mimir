"""Acceptance tests written before the feature, kept only if they fail on the code as it is."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mimir.agent.procedure import is_test, python_for, run_suite
from mimir.agent.syntax import errors as syntax_problems
from mimir.agent.syntax import language_of
from mimir.build.plan import Step
from mimir.llm.base import GenerationOptions, LLMMessage, ModelError

ACCEPTANCE_SYSTEM = """You write the acceptance tests for a feature before it is built.

Test only behaviour the request states, with the exact names, signatures and
values it gives. Follow the style of the existing test shown. Do not test
anything the request does not ask for. Reply with JSON:
{"test": "<the complete test file>"}"""

SCHEMA = {
    "type": "object",
    "properties": {"test": {"type": "string"}},
    "required": ["test"],
    "additionalProperties": False,
}


@dataclass(slots=True)
class Acceptance:
    repo: str
    path: str
    source: str
    failed_before: bool


def placement(root: Path, steps: list[Step]) -> tuple[str, str] | None:
    """Where an acceptance test goes, and an existing test to copy the style of."""
    paths = [s.path for s in steps if s.path]
    first = next((p for p in paths if not is_test(p)), paths[0] if paths else "")
    language = language_of(first) if first else None
    tests = sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file()
        and ".git" not in p.parts
        and is_test(p.relative_to(root).as_posix())
        and language_of(p.name) == language
    )
    if language == "go":
        folder = str(Path(first).parent)
        style = next((t for t in tests if str(Path(t).parent) == folder), tests[0] if tests else "")
        return (
            f"{folder}/mimir_acceptance_test.go" if folder != "." else "mimir_acceptance_test.go",
            style,
        )
    if language in ("typescript", "tsx", "javascript"):
        style = tests[0] if tests else ""
        folder = str(Path(style).parent) if style else str(Path(first).parent)
        suffix = ".test.ts" if language != "javascript" else ".test.js"
        return f"{folder}/mimir_acceptance{suffix}", style
    if language == "python":
        style = tests[0] if tests else ""
        folder = str(Path(style).parent) if style else "tests"
        return f"{folder}/test_mimir_acceptance.py", style
    if language == "rust":
        return "tests/mimir_acceptance.rs", tests[0] if tests else ""
    return None


async def write_acceptance(
    router: Any,
    request: str,
    repo: str,
    root: Path,
    steps: list[Step],
    command: str,
    source_root: Path,
) -> Acceptance | None:
    where = placement(root, steps)
    if where is None or not command:
        return None
    path, style = where
    example = (root / style).read_text(encoding="utf-8", errors="replace")[:3000] if style else ""
    shown = "\n\n".join(
        f"--- {p}\n{(root / p).read_text(encoding='utf-8', errors='replace')[:2500]}"
        for p in dict.fromkeys(s.path for s in steps if s.path and (root / s.path).exists())
    )
    prompt = (
        f"Feature:\n{request}\n\nThe test file goes at {path}.\n\nExisting test, for style:\n"
        f"--- {style}\n{example}\n\nCode the feature changes:\n{shown[:8000]}"
    )
    try:
        response = await router.chat(
            [LLMMessage.system(ACCEPTANCE_SYSTEM), LLMMessage.user(prompt)],
            options=GenerationOptions(
                temperature=0.0,
                max_tokens=2000,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "test", "schema": SCHEMA},
                },
            ),
            purpose="build:acceptance",
        )
        source = str(json.loads(response.content or "{}").get("test", ""))
    except (ModelError, ValueError):
        return None
    language = language_of(path)
    if not source.strip() or (language and syntax_problems(source, language)):
        return None
    if not re.search(
        r"\b(assert|expect|t\.(Error|Fatal)|Errorf|Fatalf|assert_eq!|assertEquals)\b", source
    ):
        return None
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    try:
        run = await asyncio.to_thread(run_suite, root, command, python_for(root, source_root))
    finally:
        target.unlink(missing_ok=True)
    if run.passed:
        return None
    return Acceptance(repo, path, source, True)


__all__ = ["Acceptance", "placement", "write_acceptance"]
