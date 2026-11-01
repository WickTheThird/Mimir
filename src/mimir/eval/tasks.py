"""Agentic coding tasks over one realistic project, graded by hidden tests."""

from __future__ import annotations

import contextlib
import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from mimir.agent.loop import CodingAgent
from mimir.agent.procedure import SOURCE_SUFFIXES, run_procedure
from mimir.decide import LocalDecider, build_decider
from mimir.eval.coding import worktree_diff
from mimir.logging import get_logger
from mimir.tools.code import tool_homes
from mimir.tools.repo import get_repository_directory
from mimir.worktree import WorktreeError, WorktreeManager

log = get_logger(__name__)

CORPUS = Path(__file__).parent / "corpus" / "tasks.yaml"
HELDOUT = Path(__file__).parent / "corpus" / "tasks_heldout.yaml"
HELDOUT2 = Path(__file__).parent / "corpus" / "tasks_heldout2.yaml"
GO = Path(__file__).parent / "corpus" / "tasks_go.yaml"
TS = Path(__file__).parent / "corpus" / "tasks_ts.yaml"
CORPORA = {"main": CORPUS, "heldout1": HELDOUT, "heldout2": HELDOUT2, "go": GO, "ts": TS}
PROJECTS = Path(__file__).parent / "corpus" / "projects"


@dataclass(slots=True)
class Edit:
    path: str
    find: str = ""
    replace: str = ""
    all: bool = False


@dataclass(slots=True)
class Task:
    id: str
    instruction: str
    project: str
    test_command: str
    pair: str = ""
    mutate: list[Edit] = field(default_factory=list)
    reference: list[Edit] = field(default_factory=list)
    hidden_tests: dict[str, str] = field(default_factory=dict)
    expect_max_lines_changed: int | None = None
    expect_files: list[str] = field(default_factory=list)
    expect_files_untouched: list[str] = field(default_factory=list)
    expect_absent_in_repo: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TaskResult:
    task_id: str
    pair: str
    mode: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    diff: str = ""
    lines_changed: int = 0
    duration_s: float = 0.0
    detail: dict[str, Any] = field(default_factory=dict)


def load_tasks(path: Path = CORPUS) -> list[Task]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    tasks = []
    for case in raw.get("cases", []):
        case = dict(case)
        for key in ("mutate", "reference"):
            case[key] = [Edit(**e) for e in case.get(key, [])]
        case.setdefault("project", raw["project"])
        case.setdefault("test_command", raw["test_command"])
        tasks.append(Task(**case))
    return tasks


class EditMismatch(ValueError):
    pass


def apply_edits(root: Path, edits: list[Edit]) -> None:
    """Apply find/replace edits; a find that does not match exactly once is an error."""
    for e in edits:
        target = root / e.path
        text = target.read_text(encoding="utf-8")
        count = text.count(e.find)
        if count == 0 or (count > 1 and not e.all):
            raise EditMismatch(f"{e.path}: find matched {count} times: {e.find[:60]!r}")
        text = text.replace(e.find, e.replace) if e.all else text.replace(e.find, e.replace, 1)
        target.write_text(text, encoding="utf-8")


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout


def build_project(task: Task, base: Path) -> Path:
    """The project with the task's mutation applied, committed as the starting point."""
    root = base / task.id
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree(
        PROJECTS / task.project, root, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache")
    )
    apply_edits(root, task.mutate)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    _git(root, "add", ".")
    _git(
        root, "-c", "user.email=eval@mimir", "-c", "user.name=mimir", "commit", "-q", "-m", "start"
    )
    return root


def run_tests(root: Path, command: str, timeout: int = 120) -> tuple[bool | None, str]:
    cmd = (
        command.replace("python ", f"{sys.executable} ", 1)
        if command.startswith("python ")
        else command
    )
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env={
                **tool_homes(),
                "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
                "HOME": str(root),
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )
    except subprocess.SubprocessError as exc:
        return None, str(exc)
    return proc.returncode == 0, (proc.stdout + proc.stderr)[-3000:]


def lines_changed(diff: str) -> int:
    return sum(
        1
        for line in diff.splitlines()
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    )


def _touched(diff: str) -> set[str]:
    return {line[6:] for line in diff.splitlines() if line.startswith("+++ b/")} | {
        line[6:] for line in diff.splitlines() if line.startswith("--- a/")
    }


def grade(task: Task, root: Path) -> tuple[list[str], str, str]:
    """Diff checks, then hidden tests written in and the whole suite run."""
    diff = worktree_diff(root)
    failures: list[str] = []
    touched = _touched(diff)
    if task.expect_max_lines_changed is not None:
        n = lines_changed(diff)
        if n > task.expect_max_lines_changed:
            failures.append(f"{n} lines changed, at most {task.expect_max_lines_changed} expected")
    for path in task.expect_files:
        if path not in touched:
            failures.append(f"{path} was not changed")
    for path in task.expect_files_untouched:
        if path in touched:
            failures.append(f"{path} must not be changed")
    for needle in task.expect_absent_in_repo:
        hits = [
            p
            for p in root.rglob("*")
            if ".git" not in p.parts
            and p.suffix in SOURCE_SUFFIXES
            and p.is_file()
            and needle in p.read_text(encoding="utf-8", errors="replace")
        ]
        if hits:
            failures.append(f"{needle!r} still in {sorted(str(h.relative_to(root)) for h in hits)}")
    for rel, content in task.hidden_tests.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")
    passed, output = run_tests(root, task.test_command)
    if passed is not True:
        failures.append("tests failed after the change" if passed is False else "tests did not run")
    return failures, diff, output


async def run_task(task: Task, runner: Any, base: Path, mode: str = "procedure") -> TaskResult:
    """One task in a fresh worktree, by the free loop or by the procedure."""
    started = time.time()
    root = build_project(task, base)
    directory = get_repository_directory(runner.settings)
    directory.register_session(task.id, root, f"coding task {task.id}")
    manager = WorktreeManager(runner.settings.home)
    with contextlib.suppress(WorktreeError):
        manager.discard(manager.find(root, f"eval-{task.id}"))
    stale = manager.path_for(root, f"eval-{task.id}")
    if stale.exists():
        shutil.rmtree(stale)
    worktree = manager.create(root, f"eval-{task.id}")
    view = f"{worktree.name}-worktree"
    directory.register_session(view, worktree.root, "eval worktree")
    detail: dict[str, Any] = {}
    try:
        if mode == "loop":
            agent = CodingAgent(
                router=runner.router,
                registry=runner.registry,
                tool_context=runner.tool_context(None),
                task=worktree.name,
                repo=task.id,
                view=view,
                worktree_root=worktree.root,
                settings=runner.settings,
            )
            async for _ in agent.run(task.instruction):
                pass
            o = agent.outcome
            detail = {"stopped": o.stopped, "steps": o.steps, "tool_calls": o.tool_calls}
        else:
            decider = build_decider(runner.settings, router=runner.router)
            if not getattr(decider, "available", False):
                decider = LocalDecider(runner.router)
            report = await run_procedure(
                runner.router,
                worktree.root,
                task.instruction,
                test_command=task.test_command,
                decider=decider,
            )
            detail = report.as_dict()
        failures, diff, output = grade(task, worktree.root)
        if failures:
            detail["test_output"] = output[-1500:]
        return TaskResult(
            task.id,
            task.pair,
            mode,
            not failures,
            failures,
            diff,
            lines_changed(diff),
            round(time.time() - started, 1),
            detail,
        )
    finally:
        with contextlib.suppress(WorktreeError):
            manager.discard(worktree)


def summarise(results: list[TaskResult], model: str, mode: str) -> dict[str, Any]:
    pairs: dict[str, list[bool]] = {}
    for r in results:
        if r.pair:
            pairs.setdefault(r.pair, []).append(r.passed)
    full = [v for v in pairs.values() if len(v) >= 2]
    return {
        "model": model,
        "mode": mode,
        "total": len(results),
        "passed": sum(r.passed for r in results),
        "pair_consistency": round(sum(all(v) for v in full) / len(full), 3) if full else None,
        "elapsed_s": round(sum(r.duration_s for r in results)),
    }


def to_json(results: list[TaskResult], model: str, mode: str) -> str:
    return json.dumps(
        {
            **summarise(results, model, mode),
            "results": [
                {
                    "task_id": r.task_id,
                    "pair": r.pair,
                    "passed": r.passed,
                    "failures": r.failures,
                    "lines_changed": r.lines_changed,
                    "duration_s": r.duration_s,
                    "detail": r.detail,
                    "diff": r.diff[:5000],
                }
                for r in results
            ],
        },
        indent=1,
        default=str,
    )


__all__ = [
    "Edit",
    "Task",
    "TaskResult",
    "apply_edits",
    "build_project",
    "grade",
    "load_tasks",
    "run_task",
    "run_tests",
    "summarise",
    "to_json",
]
