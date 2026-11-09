"""Map benchmark: how-it-works questions over real repositories, graded by the facts reached."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from mimir.explore import gates
from mimir.explore.agent import Fact
from mimir.explore.mapper import build_map, concept_words
from mimir.explore.run import Exploration, explore
from mimir.investigate.repos import describe, mentioned

REAL = Path(__file__).parent / "corpus" / "maps_real.yaml"
HELDOUT_GATES = Path(__file__).parent / "corpus" / "maps_gates_heldout.yaml"


@dataclass(slots=True)
class Case:
    id: str
    question: str
    expect: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class GateCase:
    pair: str
    question: str
    cluster: bool
    web: bool


def load(path: Path = REAL) -> tuple[list[str], list[Case], list[GateCase]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = [Case(**c) for c in raw.get("cases") or []]
    pairs = [GateCase(p["pair"], **c) for p in raw.get("gates") or [] for c in p["cases"]]
    return raw["repos"], cases, pairs


def reached(fact: Fact, item: dict[str, Any]) -> bool:
    if fact.kind != "code" or fact.path not in item["paths"]:
        return False
    return any(name in fact.statement or name in fact.text for name in item["names"])


def mapped(result: Exploration, item: dict[str, Any]) -> bool:
    return any(
        path in area.files for m in result.maps for area in m.areas for path in item["paths"]
    )


def grade(case: Case, result: Exploration) -> dict[str, Any]:
    found = [any(reached(f, item) for f in result.facts) for item in case.expect]
    by_map = [any(reached(f, i) for f in result.facts if f.origin == "map") for i in case.expect]
    by_explorers = [
        any(reached(f, i) for f in result.facts if f.origin != "map") for i in case.expect
    ]
    facts = result.facts
    return {
        "reached": sum(found),
        "expected": len(found),
        "missing": [
            ", ".join(i["names"][:2]) + f" in {i['paths'][0]}"
            for i, ok in zip(case.expect, found, strict=True)
            if not ok
        ],
        "mapped": sum(mapped(result, item) for item in case.expect),
        "by_map": sum(by_map),
        "by_explorers": sum(by_explorers),
        "facts": len(facts),
        "code_facts": sum(f.kind == "code" for f in facts),
        "unverified": sum(f.kind == "model" for f in facts),
        "commands": len(result.commands),
        "refused": sum(bool(c.refused) for c in result.commands),
    }


async def run_case(
    case: Case,
    known: dict[str, Path],
    *,
    router: Any,
    home: Path,
    decider: Any,
    settings: Any,
    tools: Any,
) -> dict[str, Any]:
    started = time.time()
    result = await explore(
        case.question,
        known,
        router=router,
        home=home,
        decider=decider,
        settings=settings,
        tools=tools,
    )
    graded = grade(case, result)
    return {
        "id": case.id,
        "passed": graded["reached"] == graded["expected"],
        "seconds": round(time.time() - started, 1),
        **graded,
        "gates": [g.render() for g in result.gates],
        "problems": result.problems,
    }


async def run_gate(
    case: GateCase, known: dict[str, Path], decider: Any, settings: Any
) -> dict[str, Any]:
    names = mentioned(case.question, list(known))
    summary = ""
    if names:
        found = build_map(describe(names[0], known[names[0]]), concept_words(case.question, names))
        summary = found.summary()
    decided = await gates.needs(
        case.question, summary, decider, settings, cluster_available=True, web_available=True
    )
    cluster, web = decided["cluster"], decided["web"]
    return {
        "pair": case.pair,
        "question": case.question,
        "cluster_ok": cluster.needed == case.cluster,
        "web_ok": web.needed == case.web,
        "cluster": cluster.render(),
        "web": web.render(),
    }


def gate_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    pairs: dict[str, list[bool]] = {}
    for r in results:
        pairs.setdefault(r["pair"], []).append(r["cluster_ok"] and r["web_ok"])
    return {
        "cluster": f"{sum(r['cluster_ok'] for r in results)}/{len(results)}",
        "web": f"{sum(r['web_ok'] for r in results)}/{len(results)}",
        "pairs": f"{sum(all(v) for v in pairs.values())}/{len(pairs)}",
    }


def to_json(results: list[dict[str, Any]], gate_results: list[dict[str, Any]], model: str) -> str:
    return json.dumps(
        {
            "model": model,
            "cases": results,
            "gates": gate_results,
            "gate_summary": gate_summary(gate_results) if gate_results else {},
        },
        indent=2,
    )


__all__ = ["Case", "GateCase", "gate_summary", "grade", "load", "run_case", "run_gate", "to_json"]
