"""Skills installed for other agents on this machine, indexed for MIMIR."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from mimir.knowledge.sweep import frontmatter

BODY_CHARS = 6000
STRONG = 0.5
WORD = re.compile(r"[a-z0-9]+")
COMMON = frozenset(
    re.findall(
        r"\w+",
        """
a an and are as at be by can do for from how i in is it its me my of on or our please that the
this to use using we with you your skill skills when what which will would should
""",
    )
)
FILE_TYPES = frozenset(("pdf", "docx", "pptx", "xlsx", "csv"))


@dataclass(frozen=True, slots=True)
class InstalledSkill:
    name: str
    description: str
    path: Path
    source: str

    def body(self) -> str:
        _, text = frontmatter(self.path.read_text(encoding="utf-8", errors="replace"))
        return text[:BODY_CHARS]


def roots(home: Path | None = None) -> list[tuple[str, Path]]:
    home = Path(home or Path.home())
    return [
        ("claude", home / ".claude" / "skills"),
        ("claude-plugin", home / ".claude" / "plugins"),
        ("codex", home / ".codex" / "skills"),
        ("agents", home / ".agents" / "skills"),
    ]


def discover(home: Path | None = None) -> list[InstalledSkill]:
    found: dict[str, InstalledSkill] = {}
    for source, root in roots(home):
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("SKILL.md")):
            try:
                front, _ = frontmatter(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            name = str(front.get("name") or path.parent.name).strip()
            description = " ".join(str(front.get("description") or "").split())
            if name and name not in found:
                found[name] = InstalledSkill(name, description, path, source)
    return sorted(found.values(), key=lambda s: s.name)


def _words(text: str) -> set[str]:
    return {w for w in WORD.findall(text.lower()) if w not in COMMON and len(w) > 2}


def named(skills: list[InstalledSkill], text: str) -> list[InstalledSkill]:
    """Skills the message names outright, as /name or by their full name."""
    lowered = text.lower()
    return [
        s
        for s in skills
        if f"/{s.name}" in lowered
        or re.search(rf"\b{re.escape(s.name)} skill\b", lowered)
        or ("-" in s.name and re.search(rf"\b{re.escape(s.name)}\b", lowered))
        or (s.name in FILE_TYPES and re.search(rf"\b{s.name}\b", lowered))
    ]


def select(skills: list[InstalledSkill], text: str, limit: int = 2) -> list[InstalledSkill]:
    """Named skills first, then any whose own words the message covers strongly."""
    chosen = named(skills, text)
    asked = _words(text)
    scored = []
    for skill in skills:
        if skill in chosen:
            continue
        own = _words(skill.name.replace("-", " "))
        if own and len(own & asked) / len(own) >= STRONG and len(own & asked) >= 2:
            scored.append((len(own & asked) / len(own), skill))
    chosen += [s for _, s in sorted(scored, key=lambda item: -item[0])]
    return chosen[:limit]


def instructions(skills: list[InstalledSkill]) -> str:
    if not skills:
        return ""
    parts = [f"Skill `{s.name}` ({s.source}): {s.description}\n\n{s.body()}" for s in skills]
    return (
        "The operator's installed skills that apply to this message. Follow them where "
        "they fit the tools you have:\n\n" + "\n\n---\n\n".join(parts)
    )


__all__ = ["InstalledSkill", "discover", "instructions", "named", "roots", "select"]
