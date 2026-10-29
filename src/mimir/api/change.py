"""Code changes asked for in conversation: a worktree, the procedure, a computed answer."""

from __future__ import annotations

import asyncio
import contextlib
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mimir.agent.procedure import Report, changed_paths, run_procedure
from mimir.decide import LocalDecider, build_decider
from mimir.tools.repo import get_repository_directory
from mimir.worktree import TaskWorktree, WorktreeError, WorktreeManager
from mimir.worktree.manager import slugify

DIFF_CHARS = 8000

CHANGE = re.compile(
    r"(?:^|[.!?\n]\s*)(?:please\s+|can you\s+|could you\s+)?"
    r"(?:fix|add|implement|rename|remove|delete|refactor|change|make sure|make|update|replace|"
    r"support|handle|introduce|extract|move|convert|write a test|create)\b",
    re.I,
)

BEHAVIOUR = re.compile(
    r"\b(?:should|must|needs? to|has to|may)\b(?!\s+(?:i|we|the reply|my reply)\b)", re.I
)
CODE_SIGNAL = re.compile(
    r"\b[A-Za-z_]\w*\(|\b[a-z]+_[a-z0-9_]+\b|\b[A-Z][a-z0-9]+[A-Z]\w*\b|(?i:\b(?:raises?|returns?|prints?|"
    r"crash(?:es)?|throws?|fails?|failing|traceback|exception|error|bug)\b)"
)
QUESTION_START = re.compile(
    r"^(?:so\s+|and\s+|ok\s+|well\s+)?(?:what|how|why|where|when|which|who|whose|do|does|did|is|are|was|"
    r"were|would|should (?:we|i)|could (?:we|i)|can (?:we|i)|will)\b",
    re.I,
)


@dataclass(slots=True)
class Change:
    report: Report
    worktree: TaskWorktree
    diff: str


def is_change_request(question: str) -> bool:
    text = question.strip()
    if text.endswith("?") or QUESTION_START.match(text):
        return False
    return bool(CHANGE.search(text)) or bool(BEHAVIOUR.search(text) and CODE_SIGNAL.search(text))


def task_name(question: str) -> str:
    words = re.findall(r"[a-z0-9]+", question.lower())[:6]
    return f"{slugify('-'.join(words))[:40]}-{time.strftime('%H%M%S')}"


def diff_of(root: Path) -> str:
    changed_paths(root)
    return subprocess.run(
        ["git", "-C", str(root), "diff", "HEAD"], capture_output=True, text=True, check=False
    ).stdout


def decider_for(runner: Any) -> Any:
    decider = build_decider(runner.settings, router=runner.router)
    return decider if getattr(decider, "available", False) else LocalDecider(runner.router)


async def make_change(
    runner: Any,
    repo: str | None,
    question: str,
    listener: Callable[[dict[str, Any]], None] | None = None,
) -> Change:
    resolved = get_repository_directory(runner.settings).resolve(repo)
    manager = WorktreeManager(runner.settings.home)
    worktree = await asyncio.to_thread(manager.create, resolved.root, task_name(question))
    report = await run_procedure(
        runner.router,
        worktree.root,
        question,
        source_root=resolved.root,
        decider=decider_for(runner),
        listener=listener,
    )
    diff = await asyncio.to_thread(diff_of, worktree.root)
    if not diff.strip():
        with contextlib.suppress(WorktreeError):
            await asyncio.to_thread(manager.discard, worktree)
    return Change(report, worktree, diff)


def change_markdown(change: Change) -> str:
    parts = [change.report.markdown()]
    if change.diff.strip():
        shown = (
            change.diff if len(change.diff) <= DIFF_CHARS else change.diff[:DIFF_CHARS] + "\n..."
        )
        parts.append(f"```diff\n{shown.rstrip()}\n```")
        parts.append(
            f"The change is in `{change.worktree.root}` and your checkout is untouched. "
            f"To apply it:\n\n```bash\ngit -C {change.worktree.root} diff HEAD | "
            f"git -C {change.worktree.repo_root} apply\n```"
        )
    return "\n\n".join(parts)


__all__ = [
    "Change",
    "change_markdown",
    "decider_for",
    "diff_of",
    "is_change_request",
    "make_change",
    "task_name",
]
