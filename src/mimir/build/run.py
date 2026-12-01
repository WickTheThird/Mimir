"""A feature built by a coordinator and one worker per repository, step by step."""

from __future__ import annotations

import asyncio
import contextlib
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mimir.agent.plan import checkpoint, rollback
from mimir.agent.procedure import (
    detect_test_command,
    python_for,
    run_procedure,
    run_suite,
)
from mimir.api.change import task_name
from mimir.build.acceptance import write_acceptance
from mimir.build.plan import BuildPlan, Step, plan_steps
from mimir.investigate.claims import Investigation
from mimir.investigate.plan import PARAM, ROUTE
from mimir.investigate.repos import Repo, describe
from mimir.investigate.run import investigate
from mimir.worktree import TaskWorktree, WorktreeError, WorktreeManager

STEP_ROUNDS = 2
PLAN_HEAD = "**Plan:**"


@dataclass(slots=True)
class RepoOutcome:
    name: str
    worktree: TaskWorktree
    tests_passed: bool | None = None
    test_command: str = ""
    failing: list[str] = field(default_factory=list)
    diff: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "worktree": str(self.worktree.root),
            "branch": self.worktree.branch,
            "base": self.worktree.base_commit,
            "tests_passed": self.tests_passed,
            "test_command": self.test_command,
            "failing": self.failing,
            "diff_lines": self.diff.count("\n"),
        }


@dataclass(slots=True)
class Build:
    request: str
    investigation: Investigation | None = None
    plan: BuildPlan | None = None
    repos: list[RepoOutcome] = field(default_factory=list)
    contract: list[str] = field(default_factory=list)
    acceptance: list[dict[str, Any]] = field(default_factory=list)
    stages: list[dict[str, Any]] = field(default_factory=list)
    planning: bool = False

    @property
    def done(self) -> bool:
        steps = self.plan.steps if self.plan else []
        return (
            bool(steps)
            and all(s.status == "done" for s in steps)
            and all(r.tests_passed is not False for r in self.repos)
            and not self.contract
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "request": self.request,
            "done": self.done,
            "steps": [s.as_dict() for s in (self.plan.steps if self.plan else [])],
            "problems": self.plan.problems if self.plan else [],
            "repos": [r.as_dict() for r in self.repos],
            "contract": self.contract,
            "acceptance": self.acceptance,
            "stages": self.stages,
        }

    def plan_markdown(self) -> str:
        steps = self.plan.steps if self.plan else []
        names = list(dict.fromkeys(s.repo for s in steps))
        if not steps:
            parts = [
                "**No plan.** Nothing in the repositories on this machine matched the request well "
                "enough to plan steps; the investigation below shows what was found."
            ]
        else:
            parts = [
                f"{PLAN_HEAD} {len(steps)} step{'s' if len(steps) != 1 else ''} in "
                + ", ".join(f"`{n}`" for n in names)
                + '. Nothing is changed yet. Say "do it" to build all of it, '
                'or "do step 2" for one step and the steps it needs.'
            ]
            parts.append(
                "\n".join(
                    f"{s.id}. `{s.repo}` {('`' + s.path + '`') if s.path else ''}"
                    f"{(' ' + s.target) if s.target else ''}: {s.instruction}"
                    + (
                        f" (after {', '.join(str(d) for d in s.depends_on)})"
                        if s.depends_on
                        else ""
                    )
                    for s in steps
                )
            )
        if self.plan and self.plan.problems:
            parts.append("**Plan notes**\n" + "\n".join(f"- {p}" for p in self.plan.problems))
        if self.investigation is not None:
            parts.append("**What the code has today**\n\n" + self.investigation.markdown())
        return "\n\n".join(parts)

    def markdown(self) -> str:
        if self.planning:
            return self.plan_markdown()
        head = "**Built.**" if self.done else "**Partly built.**"
        steps = self.plan.steps if self.plan else []
        landed = sum(s.status == "done" for s in steps)
        parts = [
            f"{head} {landed} of {len(steps)} steps landed across {len(self.repos)} "
            f"repositor{'y' if len(self.repos) == 1 else 'ies'}."
        ]
        if steps:
            marks = {
                "done": "done",
                "blocked": "blocked",
                "skipped": "skipped",
                "pending": "not run",
            }
            parts.append(
                "**Steps**\n"
                + "\n".join(
                    f"{s.id}. `{s.repo}` {('`' + s.path + '`') if s.path else ''}"
                    f"{(' ' + s.target) if s.target else ''}: {s.instruction[:140]} "
                    f"({marks[s.status]}"
                    f"{', ' + s.reason if s.reason else ''})"
                    for s in steps
                )
            )
        for repo in self.repos:
            tests = {True: "tests pass", False: "tests fail", None: "no tests ran"}[
                repo.tests_passed
            ]
            failing = f": {', '.join(repo.failing[:4])}" if repo.failing else ""
            parts.append(
                f"**{repo.name}**: {tests}{failing} (`{repo.test_command}`)\n\n"
                f"```bash\ngit -C {repo.worktree.root} diff {repo.worktree.base_commit[:12]} | "
                f"git -C {repo.worktree.repo_root} apply\n```"
            )
        if self.acceptance:
            parts.append(
                "**Acceptance tests**\n"
                + "\n".join(
                    f"- `{a['repo']}` `{a['path']}`: {'pass' if a['passes'] else 'fail'}"
                    + (" after a repair" if a.get("repaired") else "")
                    for a in self.acceptance
                )
            )
        if self.contract:
            parts.append("**Across repositories**\n" + "\n".join(f"- {c}" for c in self.contract))
        if self.plan and self.plan.problems:
            parts.append("**Plan notes**\n" + "\n".join(f"- {p}" for p in self.plan.problems))
        return "\n\n".join(parts)


def step_prompt(step: Step, root: Path) -> str:
    """The step alone: what to change, and where. Completion is judged on this text only."""
    if step.path and not (root / step.path).exists():
        return f"{step.instruction}\n\nCreate the new file {step.path} for this."
    where = f"`{step.target}` in {step.path}" if step.target else step.path
    return f"{step.instruction}\n\nThis changes {where}." if where else step.instruction


def prepare_new_file(root: Path, path: str) -> bool:
    """A step that creates a file gets it first, empty, so it is a target the procedure can see."""
    target = root / path
    if not path or target.exists():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    head = ""
    if path.endswith(".go"):
        sibling = next((p for p in target.parent.glob("*.go") if p != target), None)
        found = re.search(r"(?m)^package\s+(\w+)", sibling.read_text()) if sibling else None
        head = f"package {found.group(1) if found else target.parent.name}\n"
    target.write_text(head, encoding="utf-8")
    return True


def touched(root: Path) -> set[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return {line[3:].strip() for line in out.splitlines() if line.strip()}


def step_context(step: Step, request: str, done: list[Step]) -> str:
    before = "; ".join(s.instruction[:100] for s in done if s.status == "done")
    landed = f" Already done and committed: {before}." if before else ""
    return f"This is step {step.id} of a larger feature: {request[:1500]}.{landed}"


def drop_acceptance(root: Path, path: str) -> None:
    """An acceptance test that cannot be satisfied leaves, so the repository stays green."""
    if _last_is(root, "acceptance tests"):
        subprocess.run(
            ["git", "-C", str(root), "reset", "-q", "--hard", "HEAD~1"],
            capture_output=True,
            check=False,
        )
    (root / path).unlink(missing_ok=True)


def _last_is(root: Path, title: str) -> bool:
    subject = subprocess.run(
        ["git", "-C", str(root), "log", "-1", "--format=%s"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    return subject == f"checkpoint: {title}"


def diff_since(worktree: TaskWorktree) -> str:
    """Everything since the worktree was made, new files included."""
    subprocess.run(
        ["git", "-C", str(worktree.root), "add", "-N", "."], capture_output=True, check=False
    )
    return subprocess.run(
        ["git", "-C", str(worktree.root), "diff", worktree.base_commit],
        capture_output=True,
        text=True,
        check=False,
    ).stdout


def _static(literal: str) -> list[str]:
    """The fixed parts of a route, so /a/{id}/b matches code that builds it as '/a/' + id + '/b'."""
    pieces = [p for p in re.split(r"\{[^}]*\}|:\w+|<[^>]*>", literal) if len(p.strip("/")) > 1]
    return pieces or [literal]


def contract_check(request: str, outcomes: list[RepoOutcome], plan: BuildPlan) -> list[str]:
    """Each route and parameter the feature names must appear in every repository using it."""
    literals = {m.group(0).rstrip(".,") for m in ROUTE.finditer(request)}
    literals |= {m.group(0) for m in PARAM.finditer(request)}
    problems = []
    for literal in sorted(literals):
        users = {
            s.repo
            for s in plan.steps
            if literal in s.instruction or _static(literal)[0] in s.instruction
        }
        for outcome in outcomes:
            if outcome.name not in users:
                continue
            found = all(
                subprocess.run(
                    ["git", "-C", str(outcome.worktree.root), "grep", "-F", "-q", "-e", piece],
                    capture_output=True,
                    check=False,
                ).returncode
                == 0
                for piece in _static(literal)
            )
            if not found:
                problems.append(
                    f"`{literal}` is part of the feature but {outcome.name} never mentions it"
                )
    return problems


async def build(
    request: str,
    known: dict[str, Path],
    *,
    router: Any,
    home: Path,
    decider: Any = None,
    listener: Callable[[dict[str, Any]], None] | None = None,
    rounds: int = STEP_ROUNDS,
    plan_only: bool = False,
    plan: BuildPlan | None = None,
    subpaths: dict[str, str] | None = None,
    only: set[int] | None = None,
) -> Build:
    """Investigate, plan steps per repository, run one worker per repository, verify, report."""
    result = Build(request, planning=plan_only)

    def stage(name: str, started: float, **detail: Any) -> None:
        entry = {"stage": name, "seconds": round(time.time() - started, 1), **detail}
        result.stages.append(entry)
        if listener is not None:
            listener(entry)

    if plan is not None:
        result.plan = BuildPlan(plan.request, needed(plan.steps, only), plan.problems)
        repos: dict[str, Repo] = {}
        for repo_name in dict.fromkeys(s.repo for s in result.plan.steps):
            if repo_name not in known:
                result.plan.problems.append(f"{repo_name} is not on this machine")
                continue
            repos[repo_name] = describe(repo_name, known[repo_name])
            repos[repo_name].subpath = (subpaths or {}).get(repo_name, "")
        result.plan.steps = [s for s in result.plan.steps if s.repo in repos]
        stage("plan", time.time(), steps=len(result.plan.steps), reused=True)
        return await _run_steps(
            result,
            request,
            repos,
            router=router,
            home=home,
            decider=decider,
            rounds=rounds,
            stage=stage,
        )
    started = time.time()
    result.investigation = await investigate(request, known, router=router, readers=2)
    live = [
        r
        for r in result.investigation.repos
        if not (
            r["deprecated"] and r["moved_to"] in {o["name"] for o in result.investigation.repos}
        )
    ]
    stage(
        "investigate",
        started,
        repos=[r["name"] for r in live],
        claims=len(result.investigation.claims),
    )
    if not live:
        return result
    repos = {}
    for info in live:
        repo = describe(info["name"], Path(info["root"]))
        repo.subpath = info.get("subpath", "")
        repos[repo.name] = repo

    started = time.time()
    result.plan = await plan_steps(router, request, result.investigation, repos)
    stage("plan", started, steps=len(result.plan.steps), problems=len(result.plan.problems))
    if plan_only:
        return result
    result.plan.steps = needed(result.plan.steps, only)
    return await _run_steps(
        result,
        request,
        repos,
        router=router,
        home=home,
        decider=decider,
        rounds=rounds,
        stage=stage,
    )


def needed(steps: list[Step], only: set[int] | None) -> list[Step]:
    """The steps asked for and every step they depend on, in plan order."""
    if not only:
        return list(steps)
    by_id = {s.id: s for s in steps}
    keep: set[int] = set()
    todo = [i for i in only if i in by_id]
    while todo:
        step_id = todo.pop()
        if step_id not in keep:
            keep.add(step_id)
            todo.extend(d for d in by_id[step_id].depends_on if d in by_id)
    return [s for s in steps if s.id in keep]


async def _run_steps(
    result: Build,
    request: str,
    repos: dict[str, Repo],
    *,
    router: Any,
    home: Path,
    decider: Any,
    rounds: int,
    stage: Callable[..., None],
) -> Build:
    assert result.plan is not None
    manager = WorktreeManager(home)
    name = task_name(request)
    worktrees: dict[str, TaskWorktree] = {}
    for repo_name in dict.fromkeys(s.repo for s in result.plan.steps):
        root = repos[repo_name].root
        with contextlib.suppress(WorktreeError):
            manager.discard(manager.find(root, name))
        worktrees[repo_name] = await asyncio.to_thread(manager.create, root, name)
    finished = {s.id: asyncio.Event() for s in result.plan.steps}

    started = time.time()
    written = await asyncio.gather(
        *(
            write_acceptance(
                router,
                request,
                name,
                worktrees[name].root,
                [s for s in result.plan.steps if s.repo == name],
                detect_test_command(worktrees[name].root),
                repos[name].root,
            )
            for name in worktrees
        )
    )
    acceptance = {a.repo: a for a in written if a is not None}
    result.acceptance = [
        {"repo": a.repo, "path": a.path, "passes": None} for a in acceptance.values()
    ]
    stage("acceptance", started, written=sorted(acceptance))

    async def accept(repo_name: str, worktree: TaskWorktree, command: str, python: str) -> None:
        """Add the acceptance test; if it fails, the procedure fixes the code against it."""
        test = acceptance[repo_name]
        began = time.time()
        (worktree.root / test.path).parent.mkdir(parents=True, exist_ok=True)
        (worktree.root / test.path).write_text(test.source, encoding="utf-8")
        run = await asyncio.to_thread(run_suite, worktree.root, command, python)
        repaired = False
        if run.passed is False:
            await asyncio.to_thread(checkpoint, worktree.root, "acceptance tests")
            report = await run_procedure(
                router,
                worktree.root,
                f"The acceptance tests in {test.path} fail. Change the code so they pass.",
                test_command=command,
                source_root=repos[repo_name].root,
                decider=decider,
                max_rounds=3,
                context=f"The feature: {request[:1500]}",
            )
            repaired = report.outcome == "done"
            if not repaired:
                await asyncio.to_thread(rollback, worktree.root)
            run = await asyncio.to_thread(run_suite, worktree.root, command, python)
        if run.passed is True:
            await asyncio.to_thread(checkpoint, worktree.root, "acceptance")
        else:
            await asyncio.to_thread(drop_acceptance, worktree.root, test.path)
        for entry in result.acceptance:
            if entry["repo"] == repo_name:
                entry["passes"] = run.passed is True
                entry["repaired"] = repaired
        stage("accept", began, repo=repo_name, passes=run.passed is True, repaired=repaired)

    async def worker(repo_name: str) -> None:
        worktree = worktrees[repo_name]
        command = detect_test_command(worktree.root)
        python = python_for(worktree.root, repos[repo_name].root)
        for step in [s for s in result.plan.steps if s.repo == repo_name]:
            for dep in step.depends_on:
                await finished[dep].wait()
            needed = [s for s in result.plan.steps if s.id in step.depends_on]
            if any(s.status != "done" for s in needed):
                step.status, step.reason = "skipped", "a step it needs did not land"
                finished[step.id].set()
                continue
            began = time.time()
            done = [s for s in result.plan.steps if s.status == "done"]
            created = await asyncio.to_thread(prepare_new_file, worktree.root, step.path)
            report = await run_procedure(
                router,
                worktree.root,
                step_prompt(step, worktree.root),
                test_command=command,
                source_root=repos[repo_name].root,
                decider=decider,
                max_rounds=rounds,
                context=step_context(step, request, done),
            )
            step.seconds = round(time.time() - began, 1)
            step.trace = report.stages[-6:]
            changed = await asyncio.to_thread(touched, worktree.root)
            missed = bool(step.path) and report.outcome == "done" and step.path not in changed
            if created and report.outcome == "already_done":
                missed = True
            if missed:
                report.outcome, report.reason = "blocked", f"{step.path} was not changed"
            if report.outcome in ("done", "already_done"):
                step.status = "done"
                step.checkpoint = await asyncio.to_thread(
                    checkpoint, worktree.root, f"step {step.id}"
                )
                step.reason = "already there" if report.outcome == "already_done" else ""
            else:
                await asyncio.to_thread(rollback, worktree.root)
                step.status, step.reason = "blocked", report.reason[:120]
            stage("step", began, id=step.id, repo=repo_name, status=step.status)
            finished[step.id].set()
        if repo_name in acceptance:
            await accept(repo_name, worktree, command, python)
        run = (
            await asyncio.to_thread(run_suite, worktree.root, command, python) if command else None
        )
        outcome = RepoOutcome(
            repo_name,
            worktree,
            run.passed if run else None,
            command,
            run.failing if run else [],
            await asyncio.to_thread(diff_since, worktree),
        )
        result.repos.append(outcome)

    started = time.time()
    await asyncio.gather(*(worker(name) for name in worktrees))
    result.repos.sort(key=lambda r: list(worktrees).index(r.name))
    result.contract = contract_check(request, result.repos, result.plan)
    stage(
        "verify", started, repos=len(result.repos), contract=len(result.contract), done=result.done
    )
    return result


__all__ = [
    "PLAN_HEAD",
    "Build",
    "RepoOutcome",
    "build",
    "contract_check",
    "needed",
    "step_context",
    "step_prompt",
]
