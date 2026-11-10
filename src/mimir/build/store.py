"""Plans kept between turns, so "do it" builds the plan the operator read."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from mimir.build.plan import BuildPlan, Step


def key(request: str) -> str:
    return hashlib.sha256(" ".join(request.split()).encode()).hexdigest()[:16]


def _path(home: Path, request: str) -> Path:
    return home / "plans" / f"{key(request)}.json"


def save(home: Path, plan: BuildPlan, subpaths: dict[str, str]) -> Path:
    path = _path(home, plan.request)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "request": plan.request,
        "problems": plan.problems,
        "subpaths": subpaths,
        "steps": [
            {
                k: v
                for k, v in s.as_dict().items()
                if k not in ("status", "reason", "checkpoint", "seconds", "trace")
            }
            for s in plan.steps
        ],
    }
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def load(home: Path, request: str) -> tuple[BuildPlan, dict[str, str]] | None:
    path = _path(home, request)
    if not path.is_file():
        return None
    try:
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        steps = [Step(**s) for s in data["steps"]]
    except (ValueError, KeyError, TypeError):
        return None
    return BuildPlan(data["request"], steps, list(data.get("problems", []))), dict(
        data.get("subpaths", {})
    )


__all__ = ["key", "load", "save"]
