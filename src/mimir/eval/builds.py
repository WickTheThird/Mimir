"""Feature benchmark: multi-step and cross-repository features, graded by hidden tests in each repo."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from mimir.agent.procedure import detect_test_command
from mimir.build.run import build
from mimir.eval.investigations import build_repos
from mimir.eval.tasks import run_tests

CORPUS = Path(__file__).parent / "corpus" / "builds.yaml"


@dataclass(slots=True)
class BuildCase:
    id: str
    projects: list[str]
    request: str
    hidden_tests: dict[str, dict[str, str]] = field(default_factory=dict)


def load(path: Path = CORPUS) -> list[BuildCase]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [BuildCase(**c) for c in raw["cases"]]


def references(path: Path = CORPUS) -> dict[str, dict[str, list[dict[str, str]]]]:
    return yaml.safe_load(path.read_text(encoding="utf-8")).get("references", {})


def apply_reference(root: Path, edits: list[dict[str, str]]) -> None:
    for edit in edits:
        target = root / edit["path"]
        if "create" in edit:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(edit["create"], encoding="utf-8")
            continue
        text = target.read_text(encoding="utf-8")
        if text.count(edit["find"]) != 1:
            raise ValueError(f"{edit['path']}: find matched {text.count(edit['find'])} times")
        target.write_text(text.replace(edit["find"], edit["replace"], 1), encoding="utf-8")


def grade(case: BuildCase, worktrees: dict[str, Path]) -> list[str]:
    failures = []
    for project in case.projects:
        root = worktrees.get(project)
        if root is None:
            failures.append(f"{project} was never changed")
            continue
        for rel, content in case.hidden_tests.get(project, {}).items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(content, encoding="utf-8")
        passed, output = run_tests(root, detect_test_command(root), timeout=300)
        if passed is not True:
            failures.append(f"{project}: tests fail: {output[-2500:]}")
    return failures


async def run_case(case: BuildCase, base: Path, router: Any, home: Path) -> dict[str, Any]:
    started = time.time()
    known = build_repos(case.projects, base / case.id)
    result = await build(case.request, known, router=router, home=home)
    worktrees = {r.name: r.worktree.root for r in result.repos}
    failures = grade(case, worktrees)
    return {
        "case_id": case.id,
        "passed": not failures,
        "failures": failures,
        "seconds": round(time.time() - started, 1),
        "build": result.as_dict(),
    }


def to_json(results: list[dict[str, Any]], model: str) -> str:
    return json.dumps(
        {
            "model": model,
            "total": len(results),
            "passed": sum(r["passed"] for r in results),
            "results": results,
        },
        indent=1,
        default=str,
    )


__all__ = ["BuildCase", "apply_reference", "grade", "load", "references", "run_case", "to_json"]
