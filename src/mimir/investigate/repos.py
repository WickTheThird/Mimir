"""Every repository on the machine, at the ref that is actually live, and whether it moved."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mimir.agent.syntax import language_of
from mimir.investigate.gitread import Ref, ls_files, resolve, show

DEPRECATED = re.compile(
    r"(?i)\b(deprecated|archived|no longer (?:maintained|used|in use)|do not use|superseded)\b"
)
MOVED = re.compile(
    r"(?i)\b(?:moved|migrated|merged|relocated)\s+(?:in)?to\s+(?:the\s+)?[`*\[]*([\w./:-]+)"
)
README_NAMES = ("README.md", "README.rst", "README", "readme.md")


@dataclass(slots=True)
class Repo:
    name: str
    root: Path
    ref: Ref
    deprecated: bool = False
    moved_to: str = ""
    languages: list[str] = field(default_factory=list)
    subpath: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "root": str(self.root),
            "ref": self.ref.ref,
            "sha": self.ref.sha,
            "deprecated": self.deprecated,
            "moved_to": self.moved_to,
            "subpath": self.subpath,
            "languages": self.languages,
        }


def moved_target(text: str) -> str:
    found = MOVED.search(text)
    if not found:
        return ""
    target = found.group(1).rstrip("/.,;:")
    return target.rsplit("/", 1)[-1].removesuffix(".git") if "/" in target else target


def describe(name: str, root: Path, ref: str | None = None) -> Repo:
    resolved = resolve(name, root, ref)
    readme = next((text for n in README_NAMES if (text := show(resolved, n))), "") or ""
    head = readme[:3000]
    files = ls_files(resolved)
    counts = Counter(lang for f in files if (lang := language_of(f)))
    return Repo(
        name=name,
        root=Path(root),
        ref=resolved,
        deprecated=bool(DEPRECATED.search(head)),
        moved_to=moved_target(head) if DEPRECATED.search(head) or MOVED.search(head) else "",
        languages=[lang for lang, _ in counts.most_common(3)],
    )


def mentioned(question: str, names: list[str]) -> list[str]:
    """Repositories the question names, longest name first so a prefix never wins."""
    lowered = question.lower().replace("_", "-")
    found = []
    for name in sorted(names, key=len, reverse=True):
        spaced = name.lower().replace("-", " ")
        if (
            re.search(rf"(?<![\w-]){re.escape(name.lower())}(?![\w-])", lowered)
            or spaced in lowered
        ) and not any(name.lower() in other.lower() for other in found):
            found.append(name)
    return found


__all__ = ["Repo", "describe", "mentioned", "moved_target"]
