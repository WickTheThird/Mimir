"""A feature split into function-sized steps per repository, checked against what exists."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from mimir.agent.procedure import SOURCE_SUFFIXES, is_test
from mimir.agent.syntax import definitions, language_of
from mimir.investigate.claims import Investigation
from mimir.investigate.gitread import ls_files, show
from mimir.investigate.repos import Repo
from mimir.llm.base import GenerationOptions, LLMMessage, ModelError

MAX_STEPS = 12
FILES_SHOWN = 120

PLAN_SYSTEM = """You split a feature into the smallest ordered steps a developer would commit.

Each step changes one function, type or file in one repository and says
exactly what to do, with the names and values the feature needs. target is
the exact name of the function, method or type the step changes, as listed
next to its file, or empty when the step adds new code or a new file. A step may
create a new file. Put tests in the same step as the code they test, or in
the step right after. List the steps a step needs first in depends_on. Use
only the repositories and files listed, or new files next to them.
Reply with JSON only."""


@dataclass(slots=True)
class Step:
    id: int
    repo: str
    path: str
    target: str
    instruction: str
    depends_on: list[int] = field(default_factory=list)
    status: str = "pending"
    reason: str = ""
    checkpoint: str = ""
    seconds: float = 0.0
    trace: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "repo": self.repo,
            "path": self.path,
            "target": self.target,
            "instruction": self.instruction,
            "depends_on": self.depends_on,
            "status": self.status,
            "reason": self.reason,
            "checkpoint": self.checkpoint,
            "seconds": self.seconds,
            "trace": self.trace,
        }


@dataclass(slots=True)
class BuildPlan:
    request: str
    steps: list[Step] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _schema(repos: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_STEPS,
                "items": {
                    "type": "object",
                    "properties": {
                        "repo": {"type": "string", "enum": repos},
                        "path": {"type": "string"},
                        "target": {"type": "string"},
                        "instruction": {"type": "string"},
                        "depends_on": {"type": "array", "items": {"type": "integer"}},
                    },
                    "required": ["repo", "path", "target", "instruction", "depends_on"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["steps"],
        "additionalProperties": False,
    }


def _inside(repo: Repo, path: str) -> bool:
    return not repo.subpath or path.startswith(repo.subpath.rstrip("/") + "/")


def repo_outline(repo: Repo, focus: set[str]) -> str:
    files = [f for f in ls_files(repo.ref) if f.endswith(SOURCE_SUFFIXES) and _inside(repo, f)]
    shown = sorted(files, key=lambda f: (f not in focus, is_test(f), f))[:FILES_SHOWN]
    lines = [f"Repository {repo.name}" + (f" (sub-path {repo.subpath})" if repo.subpath else "")]
    for path in shown:
        names = ""
        if path in focus and (language := language_of(path)):
            text = show(repo.ref, path) or ""
            names = ": " + ", ".join(d.name for d in definitions(text, language))[:300]
        lines.append(f"  {path}{names}")
    return "\n".join(lines)


def validate(raw: list[dict[str, Any]], repos: dict[str, Repo]) -> BuildPlan:
    plan = BuildPlan("")
    files = {name: set(ls_files(repo.ref)) for name, repo in repos.items()}
    for index, item in enumerate(raw[:MAX_STEPS], 1):
        name = str(item.get("repo", ""))
        path = str(item.get("path", "")).strip().lstrip("/")
        target = str(item.get("target", "")).strip()
        instruction = str(item.get("instruction", "")).strip()
        if name not in repos or not path or not instruction:
            plan.problems.append(f"step {index} dropped: no repository, path or instruction")
            continue
        repo = repos[name]
        if path not in files[name]:
            parent = str(PurePosixPath(path).parent)
            known_dirs = {str(PurePosixPath(f).parent) for f in files[name]}
            if not path.endswith(SOURCE_SUFFIXES) or (parent != "." and parent not in known_dirs):
                plan.problems.append(
                    f"step {index} dropped: {path} is neither in {name} nor beside it"
                )
                continue
            target = ""
        elif target and (language := language_of(path)):
            names = {d.name for d in definitions(show(repo.ref, path) or "", language)}
            short = {n.split(".")[-1] for n in names}
            if target not in names and target not in short:
                plan.problems.append(
                    f"step {index}: {path} has no {target}; the step names the file only"
                )
                target = ""
        depends = [
            int(d) for d in item.get("depends_on", []) if isinstance(d, int) and 0 < d < index
        ]
        plan.steps.append(Step(len(plan.steps) + 1, name, path, target, instruction, depends))
    renumber = {}
    for kept, step in enumerate(plan.steps, 1):
        renumber[step.id] = kept
    for step in plan.steps:
        step.depends_on = [renumber[d] for d in step.depends_on if d in renumber]
    return plan


async def plan_steps(
    router: Any, request: str, investigation: Investigation, repos: dict[str, Repo]
) -> BuildPlan:
    focus = {s.path for c in investigation.claims for s in c.sources if s.path}
    outline = "\n\n".join(repo_outline(repo, focus) for repo in repos.values())
    prompt = (
        f"Feature:\n{request}\n\nWhat the investigation established:\n"
        f"{investigation.markdown()[:5000]}\n\nRepositories and files:\n{outline[:9000]}"
    )
    try:
        response = await router.chat(
            [LLMMessage.system(PLAN_SYSTEM), LLMMessage.user(prompt)],
            options=GenerationOptions(
                temperature=0.0,
                max_tokens=2500,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "plan", "schema": _schema(list(repos))},
                },
            ),
            purpose="build:plan",
        )
        raw = json.loads(response.content or "{}").get("steps", [])
    except (ModelError, ValueError):
        raw = []
    plan = validate(raw, repos)
    plan.request = request
    if not plan.steps:
        plan.problems.append("no usable steps; the whole feature becomes one step per repository")
        plan.steps = [Step(i, name, "", "", request) for i, name in enumerate(repos, 1)]
    return plan


__all__ = ["BuildPlan", "Step", "plan_steps", "repo_outline", "validate"]
