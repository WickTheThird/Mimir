"""Whether to read the cluster, the web or another round: rules first, then the decider."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from mimir.decide import Choice, decide_async

LIVE = re.compile(
    r"\b(pods?|logs?|deployed|crash\w*|restart(s|ed|ing)?|namespaces?|kubectl|cluster|rollouts?|"
    r"replicas?|oom\w*|right now|live|in prod(uction)?|on (prod|staging|dev)|running in)\b",
    re.I,
)
WEB = re.compile(
    r"\b(docs?|documentation|official|upstream|vendor|changelog|release notes|latest version|"
    r"spec(ification)?|rfc|according to|third[- ]party|what does \w+ say)\b",
    re.I,
)
FLOW_ROLES = ("core", "entry", "http", "worker")
CHOICES = {
    "cluster": Choice(
        "cluster",
        ("needed", "not_needed"),
        "Whether answering needs the live state of the running service in Kubernetes: its pods, "
        "logs, events, rollouts or deployed configuration. How the code works does not need it.",
    ),
    "web": Choice(
        "web",
        ("needed", "not_needed"),
        "Whether answering needs documentation from outside these repositories: the rules of a "
        "third-party API or product the code calls, or a library's documented behaviour.",
    ),
    "enough": Choice(
        "enough",
        ("enough", "more"),
        "Whether the facts found explain the flow asked about from where it starts to where it "
        "ends, or important parts are still missing.",
    ),
}


@dataclass(slots=True)
class Gate:
    name: str
    needed: bool
    how: str
    reason: str
    probability: float | None = None

    def render(self) -> str:
        score = f" p={self.probability:.2f}" if self.probability is not None else ""
        answer = "needed" if self.needed else "not needed"
        if self.name == "enough":
            answer = "more" if self.needed else "enough"
        return f"{self.name}: {answer} ({self.how}{score}: {self.reason})"

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "needed": self.needed,
            "how": self.how,
            "reason": self.reason,
            "probability": self.probability,
        }


def _accept(verdict: Any, settings: Any) -> bool:
    if not getattr(verdict, "calibrated", False):
        return True
    decisions = getattr(settings, "decisions", None)
    least = getattr(decisions, "min_probability", 0.7)
    margin = getattr(decisions, "min_margin", 0.15)
    return verdict.probability >= least and verdict.margin >= margin


async def _ask(decider: Any, context: str, names: list[str], settings: Any) -> dict[str, Gate]:
    try:
        verdicts = await decide_async(decider, context, [CHOICES[n] for n in names])
    except Exception:  # noqa: BLE001
        verdicts = {}
    gates = {}
    who = getattr(decider, "name", "decider")
    for name in names:
        verdict = verdicts.get(name)
        if verdict is None:
            continue
        positive = verdict.choice in ("needed", "more")
        probability = verdict.probability if getattr(verdict, "calibrated", False) else None
        if _accept(verdict, settings):
            gates[name] = Gate(name, positive, who, f"chose {verdict.choice}", probability)
        else:
            gates[name] = Gate(
                name, False, "default", f"{who} unsure ({verdict.render()})", probability
            )
    return gates


async def needs(
    question: str,
    summary: str,
    decider: Any,
    settings: Any = None,
    *,
    cluster_available: bool = True,
    web_available: bool = True,
) -> dict[str, Gate]:
    """The cluster and web gates for one question and what the map found."""
    gates: dict[str, Gate] = {}
    ask: list[str] = []
    live = LIVE.search(question)
    if not cluster_available:
        gates["cluster"] = Gate("cluster", False, "unavailable", "no kubectl context here")
    elif live:
        gates["cluster"] = Gate("cluster", True, "rule", f"the question says '{live.group(0)}'")
    else:
        ask.append("cluster")
    web = WEB.search(question)
    if not web_available:
        gates["web"] = Gate("web", False, "unavailable", "web search is off")
    elif web:
        gates["web"] = Gate("web", True, "rule", f"the question says '{web.group(0)}'")
    else:
        ask.append("web")
    if ask:
        context = f"Question: {question}\n\nWhat the code shows: {summary}"
        decided = await _ask(decider, context[:7000], ask, settings)
        for name in ask:
            gates[name] = decided.get(name) or Gate(name, False, "default", "no decider answered")
    return gates


async def enough(
    question: str,
    facts: list[str],
    unread: list[tuple[str, str, bool]],
    decider: Any,
    settings: Any = None,
) -> Gate:
    """Whether to send another round: unread areas the flow passes through decide it by rule."""
    if not unread:
        return Gate("enough", False, "rule", "every area has been read")
    if len(facts) < 3:
        return Gate("enough", True, "rule", f"only {len(facts)} facts rest on the code")
    on_path = [f for f, role, connected in unread if connected and role in FLOW_ROLES]
    if on_path:
        return Gate("enough", True, "rule", f"the flow passes through unread {', '.join(on_path)}")
    context = (
        f"Question: {question}\n\nFacts found:\n"
        + "\n".join(f"- {f}" for f in facts[:40])
        + "\n\nNot read yet: "
        + ", ".join(f"{f} ({role})" for f, role, _ in unread)
    )
    decided = await _ask(decider, context[:7000], ["enough"], settings)
    return decided.get("enough") or Gate("enough", False, "default", "no decider answered")


__all__ = ["Gate", "enough", "needs"]
