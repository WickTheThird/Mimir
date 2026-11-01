"""What an investigation established: claims with their sources, and the report they make."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

VERDICTS = ("holds", "absent", "differs", "unknown")
INDEPENDENT = frozenset(
    {
        "code",
        "test",
        "config",
        "schema",
        "contract",
        "docs",
        "history",
        "runtime",
        "manifest",
        "repo",
    }
)


@dataclass(frozen=True, slots=True)
class Source:
    kind: str
    repo: str
    ref: str = ""
    path: str = ""
    line: int = 0
    excerpt: str = ""

    def cite(self) -> str:
        where = f"{self.repo}:{self.path}" if self.path else self.repo
        where += f":{self.line}" if self.line else ""
        return f"{where}@{self.ref[:9]}" if self.ref else where


@dataclass(slots=True)
class Claim:
    question: str
    verdict: str
    detail: str
    check: str
    sources: list[Source] = field(default_factory=list)
    assumed: bool = False
    searched: list[str] = field(default_factory=list)

    @property
    def kinds(self) -> set[str]:
        return {s.kind for s in self.sources if s.kind in INDEPENDENT}

    @property
    def strength(self) -> str:
        if self.verdict == "unknown":
            return "unverified"
        evidence = len(self.kinds) + (
            1 if self.verdict == "absent" and len(self.searched) > 1 else 0
        )
        return "proven" if evidence >= 2 else "likely" if evidence == 1 else "unverified"

    def as_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "verdict": self.verdict,
            "detail": self.detail,
            "check": self.check,
            "assumed": self.assumed,
            "strength": self.strength,
            "sources": [s.cite() for s in self.sources],
            "searched": self.searched,
        }


@dataclass(slots=True)
class Investigation:
    question: str
    claims: list[Claim] = field(default_factory=list)
    repos: list[dict[str, Any]] = field(default_factory=list)
    overview: str = ""
    stages: list[dict[str, Any]] = field(default_factory=list)

    def findings(self) -> list[Claim]:
        return [
            c for c in self.claims if c.verdict in ("holds", "differs") and c.check != "pattern"
        ]

    def precedents(self) -> list[Claim]:
        return [c for c in self.claims if c.check == "pattern" and c.verdict == "holds"]

    def contradictions(self) -> list[Claim]:
        return [c for c in self.claims if c.assumed and c.verdict in ("absent", "differs")]

    def unverified(self) -> list[Claim]:
        return [
            c
            for c in self.claims
            if (c.strength != "proven" and c.verdict != "absent") or c.verdict == "unknown"
        ]

    def questions(self) -> list[str]:
        asked = []
        for claim in self.contradictions():
            if claim.verdict == "absent":
                asked.append(
                    f"The request assumes {claim.question}, and the code has none. "
                    "Drop it, or should it be added?"
                )
            else:
                asked.append(
                    f"The request assumes {claim.question}, but the code differs: "
                    f"{claim.detail}. Which one is meant?"
                )
        moved = [r for r in self.repos if r.get("moved_to")]
        for repo in moved:
            asked.append(
                f"{repo['name']} says it moved to {repo['moved_to']}. "
                "Are the notes that point at the old repo still current?"
            )
        return asked

    def as_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "overview": self.overview,
            "repos": self.repos,
            "claims": [c.as_dict() for c in self.claims],
            "questions": self.questions(),
            "stages": self.stages,
        }

    def markdown(self) -> str:
        parts = [self.overview] if self.overview else []
        if self.repos:
            lines = []
            for repo in self.repos:
                note = (
                    f", deprecated, moved to {repo['moved_to']}"
                    if repo.get("moved_to")
                    else (", deprecated" if repo.get("deprecated") else "")
                )
                lines.append(f"- `{repo['name']}` at `{repo['ref']}` ({repo['sha'][:9]}{note})")
            parts.append("**Read at**\n" + "\n".join(lines))
        if self.findings():
            parts.append("**Findings**\n" + "\n".join(_line(c) for c in self.findings()))
        if self.contradictions():
            parts.append(
                "**Contradicts the request**\n" + "\n".join(_line(c) for c in self.contradictions())
            )
        if self.precedents():
            parts.append(
                "**Existing patterns to reuse**\n" + "\n".join(_line(c) for c in self.precedents())
            )
        if self.questions():
            parts.append(
                "**Questions for the owner**\n"
                + "\n".join(f"{i}. {q}" for i, q in enumerate(self.questions(), 1))
            )
        weak = [c for c in self.unverified() if c not in self.contradictions()]
        if weak:
            parts.append("**Still unverified**\n" + "\n".join(_line(c) for c in weak))
        return "\n\n".join(parts) or "Nothing could be established."


def _line(claim: Claim) -> str:
    cites = ", ".join(f"`{s.cite()}`" for s in claim.sources[:3])
    searched = f" (searched {', '.join(claim.searched[:3])})" if claim.verdict == "absent" else ""
    mark = {"proven": "", "likely": " _likely_", "unverified": " _unverified_"}[claim.strength]
    return f"- {claim.detail}{mark}" + (f": {cites}" if cites else "") + searched


__all__ = ["INDEPENDENT", "VERDICTS", "Claim", "Investigation", "Source"]
