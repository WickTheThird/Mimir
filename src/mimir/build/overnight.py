"""Several whole attempts at one change, for unattended runs: code filters, then Kev breaks ties."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mimir.agent.procedure import run_procedure
from mimir.api.change import task_name
from mimir.build.run import diff_since
from mimir.decide import Choice, decide_async
from mimir.tools.checks import run_checks
from mimir.tools.trace import code_tokens
from mimir.worktree import TaskWorktree, WorktreeManager


@dataclass(slots=True)
class Attempt:
    number: int
    worktree: TaskWorktree
    outcome: str = ""
    reason: str = ""
    checks_pass: bool = False
    missing: list[str] = field(default_factory=list)
    diff: str = ""
    seconds: float = 0.0

    @property
    def survives(self) -> bool:
        return self.outcome in ("done", "already_done") and self.checks_pass and not self.missing


@dataclass(slots=True)
class Overnight:
    instruction: str
    attempts: list[Attempt] = field(default_factory=list)
    chosen: Attempt | None = None
    how: str = ""

    def markdown(self) -> str:
        lines = [f"**{len(self.attempts)} attempts at:** {self.instruction[:200]}"]
        for a in self.attempts:
            why = (
                "survives"
                if a.survives
                else a.reason
                or (
                    "checks fail" if not a.checks_pass else f"never mentions {', '.join(a.missing)}"
                )
            )
            lines.append(
                f"- attempt {a.number}: {a.outcome or 'not run'}, {why} ({a.seconds:.0f}s)"
            )
        if self.chosen is None:
            lines.append("\nNo attempt survived the checks. Nothing to apply.")
        else:
            w = self.chosen.worktree
            lines.append(
                f"\n**Chosen: attempt {self.chosen.number}** ({self.how}). To apply it:\n```bash\n"
                f"git -C {w.root} diff {w.base_commit[:12]} | git -C {w.repo_root} apply\n```"
            )
        return "\n".join(lines)


def missing_names(instruction: str, diff: str) -> list[str]:
    """Names the instruction asks for that the diff never mentions; incomplete work passes tests."""
    return [name for name in code_tokens(instruction) if name not in diff]


async def choose(instruction: str, survivors: list[Attempt], decider: Any) -> tuple[Attempt, str]:
    """Kev breaks ties between passing attempts, never the smallest diff (often the incomplete)."""
    if len(survivors) == 1:
        return survivors[0], "the only one that passed every check"
    options = tuple(f"attempt_{a.number}" for a in survivors)
    context = f"Task: {instruction[:1500]}\n\n" + "\n\n".join(
        f"attempt_{a.number} diff:\n{a.diff[:3000]}" for a in survivors
    )
    verdicts = await decide_async(
        decider, context, [Choice("best", options, "which attempt does the task most completely")]
    )
    verdict = verdicts.get("best")
    if verdict is not None and verdict.choice in options:
        picked = survivors[options.index(verdict.choice)]
        return (
            picked,
            f"{getattr(decider, 'name', 'decider')} chose it among {len(survivors)} that passed",
        )
    return survivors[0], f"no verdict among {len(survivors)} that passed; the first was kept"


async def overnight(
    instruction: str,
    root: Path,
    *,
    router: Any,
    home: Path,
    decider: Any,
    attempts: int = 3,
    test_command: str = "",
) -> Overnight:
    """Each attempt runs the fixed procedure in its own worktree, one after another."""
    result = Overnight(instruction)
    manager = WorktreeManager(home)
    base = task_name(instruction)
    for number in range(1, attempts + 1):
        worktree = await asyncio.to_thread(manager.create, root, f"{base}-a{number}")
        attempt = Attempt(number, worktree)
        started = time.time()
        report = await run_procedure(
            router,
            worktree.root,
            instruction,
            test_command=test_command,
            source_root=root,
            decider=decider,
        )
        attempt.outcome, attempt.reason = report.outcome, report.reason[:160]
        attempt.diff = await asyncio.to_thread(diff_since, worktree)
        attempt.checks_pass = (await asyncio.to_thread(run_checks, worktree.root)).passed
        attempt.missing = missing_names(instruction, attempt.diff)
        attempt.seconds = time.time() - started
        result.attempts.append(attempt)
    survivors = [a for a in result.attempts if a.survives]
    if survivors:
        result.chosen, result.how = await choose(instruction, survivors, decider)
    return result


__all__ = ["Attempt", "Overnight", "choose", "missing_names", "overnight"]
