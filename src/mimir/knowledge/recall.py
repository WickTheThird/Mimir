"""What the operator already found: their agents' memory files first, then past session messages
from Claude Code, Codex and OpenCode."""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

import zstandard

from mimir.knowledge import opencode

STOP = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "what",
    "when",
    "where",
    "which",
    "from",
    "have",
    "has",
    "was",
    "were",
    "are",
    "our",
    "how",
    "does",
    "did",
    "can",
    "about",
    "into",
    "need",
    "find",
    "found",
    "look",
    "know",
    "there",
    "their",
    "them",
    "they",
    "then",
    "than",
    "you",
    "your",
    "use",
    "used",
    "using",
    "any",
    "all",
    "not",
    "but",
    "out",
    "get",
    "got",
    "its",
    "why",
    "who",
    "work",
    "works",
    "way",
    "make",
    "made",
    "should",
    "would",
    "could",
    "before",
    "after",
    "again",
    "remember",
    "recall",
    "earlier",
    "last",
    "time",
    "thing",
    "things",
}


MEMORY_BONUS = 4
LONGEST = 100_000


@dataclass(slots=True)
class Memory:
    source: str
    where: str
    when: str
    text: str
    score: float


def terms(query: str) -> list[str]:
    """The words worth matching, as stems, with identifiers kept whole."""
    out = []
    for word in re.findall(r"[A-Za-z0-9_./-]{3,}", query):
        lowered = word.lower().strip("./-")
        if not lowered or lowered in STOP:
            continue
        if re.search(r"[_./]|\d", lowered):
            out.append(lowered)
        else:
            out.append(lowered[:6] if len(lowered) > 6 else lowered)
    return list(dict.fromkeys(out))


def _score(text: str, wanted: list[str]) -> float:
    """Each word found counts its length; words found next to each other, as asked, count again."""
    lowered = text.lower()
    found = sum(len(t) for t in wanted if t in lowered)
    together = sum(
        len(a) + len(b)
        for a, b in pairwise(wanted)
        if re.search(re.escape(a) + r"[\w-]{0,8}[\W_]{1,3}" + re.escape(b), lowered)
    )
    return found + together


def identifier(term: str) -> bool:
    return len(term) >= 8 and bool(re.search(r"[_./]|\d", term))


def enough(text: str, wanted: list[str], need: int) -> bool:
    """Most of the words, or one exact identifier, which is specific enough alone."""
    lowered = text.lower()
    hits = [t for t in wanted if t in lowered]
    return len(hits) >= need or any(identifier(t) for t in hits)


def passages(text: str, size: int = 600) -> list[str]:
    """The text in pieces of about `size` characters, cut at line ends where it can be."""
    pieces, current = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > size:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(line[:size])
            line = line[size:]
        if len(current) + len(line) > size and current:
            pieces.append(current)
            current = ""
        current += line
    if current.strip():
        pieces.append(current)
    return pieces


def best_passage(text: str, wanted: list[str], need: int) -> tuple[float, str]:
    """The passage that holds the most of the words, so a long message cannot win on length."""
    best = (0.0, "")
    for piece in passages(text):
        if enough(piece, wanted, need):
            score = _score(piece, wanted)
            if score > best[0]:
                best = (score, re.sub(r"\s+", " ", piece).strip())
    return best


def _date(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, UTC).strftime("%Y-%m-%d")


def _paragraphs(text: str) -> list[str]:
    blocks, current = [], []
    for line in text.splitlines():
        if line.startswith("#") and current:
            blocks.append("\n".join(current))
            current = []
        current.append(line)
    if current:
        blocks.append("\n".join(current))
    return [b for b in blocks if b.strip()]


def memory_files(home: Path) -> list[Path]:
    found = list(home.glob(".claude/projects/*/memory/*.md"))
    found += list(home.glob(".codex/memories/**/*.md"))
    found += list(home.glob(".mimir/knowledge/imports/**/*.md"))
    found += list(home.glob(".mimir/memory/*/*.md"))
    return [p for p in found if p.name != "MEMORY.md"]


def session_files(home: Path) -> list[Path]:
    """Every Claude Code and Codex session, subagents and archived ones included."""
    found = list(home.glob(".claude/projects/*/*.jsonl"))
    found += list(home.glob(".claude/projects/*/*/subagents/*.jsonl"))
    for folder in (".codex/sessions", ".codex/archived_sessions"):
        found += list(home.glob(f"{folder}/**/*.jsonl"))
        found += list(home.glob(f"{folder}/**/*.jsonl.zst"))
    return found


def _raw_lines(path: Path) -> Iterable[str]:
    if path.suffix == ".zst":
        with path.open("rb") as handle:
            reader = zstandard.ZstdDecompressor().stream_reader(handle)
            yield from io.TextIOWrapper(reader, encoding="utf-8", errors="replace")
        return
    with path.open(encoding="utf-8", errors="replace") as handle:
        yield from handle


def digest(path: Path, cache: Path) -> Path | None:
    """What was said in one session, without tool output, kept until the session changes."""
    stat = path.stat()
    stamp = f"{stat.st_mtime_ns}:{stat.st_size}"
    out = cache / (hashlib.sha1(str(path).encode()).hexdigest() + ".jsonl")
    try:
        with out.open(encoding="utf-8") as handle:
            if json.loads(handle.readline()).get("stamp") == stamp:
                return out
    except (OSError, ValueError):
        pass
    cache.mkdir(parents=True, exist_ok=True)
    partial = out.with_suffix(".partial")
    try:
        with partial.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps({"stamp": stamp, "path": str(path)}) + "\n")
            for line in _raw_lines(path):
                if len(line) > LONGEST:
                    continue
                for when, text in _texts(line):
                    if text.strip():
                        handle.write(json.dumps({"w": when, "t": text}) + "\n")
    except (OSError, zstandard.ZstdError):
        partial.unlink(missing_ok=True)
        return None
    partial.replace(out)
    return out


def digests(home: Path, cache: Path) -> dict[Path, Path]:
    """Each session's digest, built only for sessions that are new or changed, OpenCode's too."""
    built: dict[Path, Path] = {}
    for path in session_files(home):
        done = digest(path, cache)
        if done is not None:
            built[done] = path
    built.update(opencode.digests(home, cache))
    return built


def _project(path: Path, home: Path) -> str:
    if path.parts and path.parts[0] == "opencode":
        return opencode.label(path)
    if ".claude" in path.parts:
        name = path.relative_to(home / ".claude" / "projects").parts[0]
        return "claude " + re.sub(r"^-Users-[^-]+-", "", name).replace("-", "/")
    if ".codex" in path.parts:
        return "codex"
    return "mimir import"


def _texts(line: str) -> Iterable[tuple[str, str]]:
    """The spoken messages in one session line: who said it and what, never tool output."""
    try:
        entry = json.loads(line)
    except ValueError:
        return
    when = str(entry.get("timestamp", ""))[:10]
    if entry.get("type") in ("user", "assistant"):
        content = (entry.get("message") or {}).get("content")
        if isinstance(content, str):
            yield when, content
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    yield when, str(part.get("text", ""))
    payload = entry.get("payload") or {}
    spoken = payload.get("type") == "message" and payload.get("role") in ("user", "assistant")
    if entry.get("type") == "response_item" and spoken:
        for part in payload.get("content") or []:
            if isinstance(part, dict) and part.get("text"):
                yield when, str(part["text"])


def _candidates(files: list[Path], wanted: list[str], limit: int) -> list[Path]:
    """Session files holding the most specific words, newest first; grep, so 2 GB takes a second."""
    if not files or not wanted:
        return []
    specific = sorted(wanted, key=len, reverse=True)[:3]
    args = ["grep", "-l", "-i", "-F"]
    for term in specific:
        args += ["-e", term]
    hits: set[str] = set()
    for chunk in range(0, len(files), 200):
        try:
            run = subprocess.run(
                [*args, *map(str, files[chunk : chunk + 200])],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        hits.update(run.stdout.splitlines())
    paths = [Path(h) for h in hits]
    return sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True)[:limit]


def recall(
    query: str,
    *,
    home: Path | None = None,
    cache: Path | None = None,
    limit: int = 8,
    files: int = 60,
) -> list[Memory]:
    """The best matching memory notes and session messages, memory notes first at equal score."""
    home = home or Path.home()
    wanted = terms(query)
    if not wanted:
        return []
    need = 1 if len(wanted) == 1 else 2
    found: list[Memory] = []
    for path in memory_files(home):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for block in _paragraphs(text):
            score, piece = best_passage(block, wanted, need)
            if piece:
                where = str(path.relative_to(home)) if path.is_relative_to(home) else str(path)
                found.append(Memory("memory", where, _date(path), piece, score + MEMORY_BONUS))
    sources = digests(home, cache or home / ".mimir" / "recall")
    for summary in _candidates(list(sources), wanted, files):
        path = sources[summary]
        best: Memory | None = None
        try:
            with summary.open(encoding="utf-8", errors="replace") as handle:
                handle.readline()
                for line in handle:
                    if not enough(line, wanted, need):
                        continue
                    said = json.loads(line)
                    score, piece = best_passage(said["t"], wanted, need)
                    if piece and (best is None or score > best.score):
                        when = said.get("w") or _date(path)
                        best = Memory("session", _project(path, home), when, piece, score)
        except (OSError, ValueError):
            continue
        if best is not None:
            found.append(best)
    found.sort(key=lambda m: m.when, reverse=True)
    found.sort(key=lambda m: (-m.score, m.source != "memory"))
    unique: dict[str, Memory] = {}
    for memory in found:
        unique.setdefault(memory.text[:200], memory)
    return list(unique.values())[:limit]


def markdown(query: str, found: list[Memory]) -> str:
    if not found:
        return (
            f'Nothing in your memory notes or past sessions matches "{query}". '
            "Try the exact identifier, endpoint or error text."
        )
    lines = [f'**What you already found about "{query}"**']
    for m in found:
        lines.append(f"- {m.when} {m.source} `{m.where}`: {m.text}")
    return "\n".join(lines)


__all__ = ["Memory", "digest", "digests", "markdown", "recall", "session_files", "terms"]
