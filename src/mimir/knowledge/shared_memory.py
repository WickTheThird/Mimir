"""One memory per project for every agent: Claude Code's notes, OpenCode's, and pinned files."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

KINDS = ("user", "feedback", "project", "reference")
PINS = Path(".mimir/pins.json")
EVERYWHERE = "*"


def project_key(root: Path) -> str:
    """The folder name Claude Code uses for a project: every non-alphanumeric becomes a dash."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(Path(root).expanduser().resolve()))


def claude_folder(home: Path, root: Path) -> Path:
    return Path(home) / ".claude" / "projects" / project_key(root) / "memory"


def own_folder(home: Path, root: Path) -> Path:
    return Path(home) / ".mimir" / "memory" / project_key(root)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "note"


def remember(
    home: Path, root: Path, name: str, description: str, body: str, kind: str = "project"
) -> Path:
    """Write or replace one note and its line in the index, in the format Claude Code uses."""
    if kind not in KINDS:
        kind = "project"
    folder = own_folder(home, root)
    folder.mkdir(parents=True, exist_ok=True)
    key = slug(name)
    path = folder / f"{key}.md"
    summary = " ".join(description.split())[:200]
    path.write_text(
        "---\n"
        f"name: {key}\n"
        f"description: {json.dumps(summary)}\n"
        "metadata:\n"
        f"  type: {kind}\n"
        "  source: opencode\n"
        f"  project: {Path(root).expanduser().resolve()}\n"
        f"  updated: {time.strftime('%Y-%m-%d')}\n"
        "---\n\n"
        f"{body.strip()}\n",
        encoding="utf-8",
    )
    index = folder / "MEMORY.md"
    lines = index.read_text(encoding="utf-8").splitlines() if index.is_file() else []
    entry = f"- [{name.strip() or key}]({key}.md) - {summary}"
    lines = [line for line in lines if f"]({key}.md)" not in line] + [entry]
    index.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


LINK = re.compile(r"\[([^\]]+)\]\(([^)]+\.md)\)\s*[-:\u2014\u2013]*\s*(.*)")
LINE = 150


def _short(line: str) -> str:
    """One index line as file, title and the start of its hook, so a long index still fits."""
    found = LINK.search(line)
    if not found:
        return line[:LINE]
    title, file, hook = found.groups()
    named = "" if title.removesuffix(".md") == Path(file).stem else f"{title} - "
    return f"- {file}: {named}{hook}"[:LINE].rstrip(" -")


def _index(folder: Path, heading: str) -> str:
    index = folder / "MEMORY.md"
    if not index.is_file():
        return ""
    lines = index.read_text(encoding="utf-8", errors="replace").splitlines()
    text = "\n".join(_short(line) for line in lines if line.strip())
    return f"{heading} (folder {folder}):\n{text}" if text else ""


def indexes(home: Path, root: Path) -> str:
    """Both agents' memory indexes for a project, each naming the folder its files live in."""
    parts = [
        _index(claude_folder(home, root), "Claude Code's memory for this project"),
        _index(own_folder(home, root), "Your own notes for this project"),
    ]
    return "\n\n".join(p for p in parts if p)


def _load(home: Path) -> dict[str, list[str]]:
    path = Path(home) / PINS
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): [str(f) for f in v] for k, v in value.items() if isinstance(v, list)}


def _save(home: Path, pins: dict[str, list[str]]) -> None:
    path = Path(home) / PINS
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = {k: v for k, v in pins.items() if v}
    path.write_text(json.dumps(kept, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def scope(root: Path | None) -> str:
    return EVERYWHERE if root is None else str(Path(root).expanduser().resolve())


def pin(home: Path, file: Path, root: Path | None) -> str:
    target = Path(file).expanduser().resolve()
    if not target.is_file():
        raise FileNotFoundError(f"no file at {target}")
    pins = _load(home)
    where = scope(root)
    pins.setdefault(where, [])
    if str(target) not in pins[where]:
        pins[where].append(str(target))
    _save(home, pins)
    return where


def unpin(home: Path, file: Path) -> list[str]:
    target = str(Path(file).expanduser().resolve())
    pins = _load(home)
    removed = [where for where, files in pins.items() if target in files]
    for where in removed:
        pins[where].remove(target)
    _save(home, pins)
    return removed


def pinned(home: Path, root: Path | None = None) -> dict[str, list[str]]:
    pins = _load(home)
    if root is None:
        return pins
    here = scope(root)
    return {k: v for k, v in pins.items() if k in (EVERYWHERE, here)}


def context(home: Path, root: Path, limit: int = 12000) -> str:
    """What an agent starting in this project should know exists: memory indexes, pinned files."""
    parts = []
    found = indexes(home, root)
    if found:
        parts.append(
            "Memory from earlier sessions. Read a note's file when its line matches the task; "
            "`mimir.recall` searches all notes and past sessions.\n\n" + found
        )
    for where, files in pinned(home, root).items():
        for name in files:
            path = Path(name)
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            scope_note = "every project" if where == EVERYWHERE else "this project"
            parts.append(f"Pinned file {path} (pinned for {scope_note}):\n{text}")
    joined = "\n\n".join(parts)
    if len(joined) <= limit:
        return joined
    return (
        joined[:limit] + f"\n\n(cut at {limit} characters; read the files named above for the rest)"
    )


__all__ = [
    "claude_folder",
    "context",
    "indexes",
    "own_folder",
    "pin",
    "pinned",
    "project_key",
    "remember",
    "unpin",
]
