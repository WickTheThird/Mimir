"""Investigation benchmark: questions over the corpus projects, graded by the claims they make."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from mimir.investigate.claims import Claim, Investigation
from mimir.investigate.run import investigate

CORPUS = Path(__file__).parent / "corpus" / "investigations.yaml"
REAL = Path(__file__).parent / "corpus" / "investigations_real.yaml"
PROJECTS = Path(__file__).parent / "corpus" / "projects"


@dataclass(slots=True)
class Case:
    id: str
    question: str
    expect: list[dict[str, Any]] = field(default_factory=list)
    forbid: list[dict[str, Any]] = field(default_factory=list)


def load(path: Path = CORPUS) -> tuple[list[str], list[Case]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return raw["repos"], [Case(**c) for c in raw["cases"]]


def build_repos(names: list[str], base: Path) -> dict[str, Path]:
    """Each project as its own git repository with an origin/main, the way a real checkout is."""
    known = {}
    for name in names:
        root = base / name
        if root.exists():
            shutil.rmtree(root)
        shutil.copytree(
            PROJECTS / name,
            root,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "node_modules"),
        )
        run = ["git", "-C", str(root)]
        subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
        subprocess.run([*run, "add", "."], check=True)
        subprocess.run(
            [
                *run,
                "-c",
                "user.email=eval@mimir",
                "-c",
                "user.name=mimir",
                "commit",
                "-q",
                "-m",
                "start",
            ],
            check=True,
        )
        subprocess.run([*run, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
        known[name] = root
    return known


def _about(claim: Claim, word: str) -> bool:
    return word.lower() in (claim.question + " " + claim.detail).lower()


def matches(claim: Claim, item: dict[str, Any], contradictions: list[Claim]) -> bool:
    if item.get("check") and claim.check != item["check"]:
        return False
    if item.get("about") and not _about(claim, item["about"]):
        return False
    if item.get("verdict") and claim.verdict != item["verdict"]:
        return False
    if item.get("cites") and not any(item["cites"] in s.path for s in claim.sources):
        return False
    if item.get("repo") and not any(s.repo == item["repo"] for s in claim.sources):
        return False
    return not (item.get("contradicts") and claim not in contradictions)


def grade(case: Case, result: Investigation) -> list[str]:
    contradictions = result.contradictions()
    failures = []
    for item in case.expect:
        if not any(matches(c, item, contradictions) for c in result.claims):
            failures.append(f"missing {item}")
    for item in case.forbid:
        if any(matches(c, item, contradictions) for c in result.claims):
            failures.append(f"forbidden {item}")
    return failures


async def run_case(case: Case, known: dict[str, Path], router: Any = None) -> dict[str, Any]:
    started = time.time()
    result = await investigate(
        case.question, known, router=router, readers=0, memory_home=Path("/nonexistent")
    )
    failures = grade(case, result)
    return {
        "case_id": case.id,
        "passed": not failures,
        "failures": failures,
        "seconds": round(time.time() - started, 1),
        "claims": [c.as_dict() for c in result.claims],
        "stages": result.stages,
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


__all__ = ["REAL", "Case", "build_repos", "grade", "load", "matches", "run_case", "to_json"]
