"""A sweep of the operator's memory, instructions, sessions and shell history into one profile."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from mimir.knowledge.agent_memory import discover_memory_files
from mimir.logging import get_logger
from mimir.redaction import redact

log = get_logger(__name__)

REQUEST_CHARS = 400
COMMAND_CHARS = 300
KEEP_REQUESTS = 12
KEEP_COMMANDS = 80
INSTRUCTION_FILES = ("CLAUDE.md", "AGENTS.md", "MIMIR.md")
NEXT_HINT = re.compile(
    r"(?i)^\s*(?:[-*]\s+|#+\s+|\d+\.\s+)?(?:\*\*)?(?:next step|next concrete|next:|todo|to do:|"
    r"pending|open:|still open|deferred|not yet (?:built|done|run|measured))|(?-i:\bNEXT STEP\b)"
)
NOISE = re.compile(
    r"^\s*(<|\[Request interrupted|Caveat:|This session is being continued|"
    r"The following is the Codex agent history)"
)
INSPECT = frozenset(
    re.findall(
        r"\w+",
        """
sed grep rg cat ls head tail wc pgrep pkill date echo find cd clear pwd which sleep true
until for while ps du file stat open awk sort uniq tr cut printf diff
""",
    )
)
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


@dataclass(slots=True)
class Source:
    kind: str
    path: Path


@dataclass(slots=True)
class SweepStats:
    seen: int = 0
    read: int = 0
    skipped: int = 0
    seconds: float = 0.0
    by_kind: Counter = field(default_factory=Counter)

    def summary(self) -> str:
        kinds = ", ".join(f"{n} {k}" for k, n in sorted(self.by_kind.items()))
        counts = f"{self.read} read, {self.skipped} unchanged"
        return f"{self.seen} sources ({kinds}), {counts}, {self.seconds:.1f}s"


def discover(home: Path | None = None, extra_roots: tuple[Path, ...] = ()) -> list[Source]:
    """Every source the sweep reads on this machine."""
    home = Path(home or Path.home())
    sources = [Source("memory", p) for p in discover_memory_files(home)]
    claude = home / ".claude" / "projects"
    if claude.is_dir():
        sources += [Source("claude_session", p) for p in sorted(claude.glob("*/*.jsonl"))]
    codex = home / ".codex" / "sessions"
    if codex.is_dir():
        sources += [Source("codex_session", p) for p in sorted(codex.rglob("*.jsonl"))]
    for name in (".zsh_history", ".bash_history"):
        if (home / name).is_file():
            sources.append(Source("shell", home / name))
    for root in extra_roots:
        for name in INSTRUCTION_FILES:
            if (Path(root) / name).is_file():
                sources.append(Source("instructions", Path(root) / name))
    return sources


def _key(path: Path) -> str:
    return hashlib.sha256(str(path).encode()).hexdigest()[:24]


def _clip(text: str, limit: int) -> str:
    text = redact(" ".join(str(text).split()))
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _user_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
        ]
        return "\n".join(p for p in parts if p)
    return ""


def _claude_facts(path: Path, start: int, facts: dict[str, Any]) -> int:
    with path.open("rb") as handle:
        handle.seek(start)
        for raw in handle:
            try:
                line = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            stamp = line.get("timestamp") or ""
            if line.get("cwd"):
                facts["cwd"] = line["cwd"]
            if line.get("gitBranch"):
                facts["branch"] = line["gitBranch"]
            if line.get("type") == "custom-title" and line.get("customTitle"):
                facts["title"] = _clip(line["customTitle"], 120)
            if stamp:
                facts["first"] = facts.get("first") or stamp
                facts["last"] = max(facts.get("last") or "", stamp)
            message = line.get("message") or {}
            if (
                line.get("type") == "user"
                and not line.get("isMeta")
                and not line.get("isSidechain")
            ):
                text = _user_text(message.get("content"))
                if text.strip() and not NOISE.match(text):
                    facts["requests"].append([stamp, _clip(text, REQUEST_CHARS)])
            if line.get("type") == "assistant" and isinstance(message.get("content"), list):
                for block in message["content"]:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    data = block.get("input") or {}
                    if block.get("name") == "Bash" and data.get("command"):
                        facts["commands"].append([stamp, _clip(data["command"], COMMAND_CHARS)])
                    elif block.get("name") in EDIT_TOOLS and data.get("file_path"):
                        facts["files"][str(data["file_path"])] = (
                            facts["files"].get(str(data["file_path"]), 0) + 1
                        )
        return handle.tell()


def _codex_facts(path: Path, start: int, facts: dict[str, Any]) -> int:
    with path.open("rb") as handle:
        handle.seek(start)
        for raw in handle:
            try:
                line = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            payload = line.get("payload") if isinstance(line.get("payload"), dict) else line
            stamp = line.get("timestamp") or ""
            if stamp:
                facts["first"] = facts.get("first") or stamp
                facts["last"] = max(facts.get("last") or "", stamp)
            if payload.get("cwd"):
                facts["cwd"] = payload["cwd"]
            if payload.get("type") == "message" and payload.get("role") == "user":
                text = _user_text(payload.get("content")) or " ".join(
                    b.get("text", "") for b in payload.get("content") or [] if isinstance(b, dict)
                )
                if text.strip() and not NOISE.match(text):
                    facts["requests"].append([stamp, _clip(text, REQUEST_CHARS)])
            if payload.get("type") in ("function_call", "local_shell_call"):
                args = payload.get("arguments") or payload.get("action") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                command = args.get("command") if isinstance(args, dict) else None
                if isinstance(command, list):
                    command = " ".join(str(c) for c in command)
                if command:
                    facts["commands"].append([stamp, _clip(command, COMMAND_CHARS)])
        return handle.tell()


def _shell_facts(path: Path, facts: dict[str, Any]) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        command = re.sub(r"^: \d+:\d+;", "", line).strip()
        if command:
            facts["commands"].append(["", _clip(command, COMMAND_CHARS)])


def frontmatter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---"):
        return {}, text
    head, sep, body = text[3:].partition("\n---")
    if not sep:
        return {}, text
    try:
        data = yaml.safe_load(head) or {}
    except yaml.YAMLError:
        return {}, text
    rest = body.split("\n", 1)[1] if "\n" in body else ""
    return (data if isinstance(data, dict) else {}), rest.lstrip("\n")


def _memory_facts(path: Path, facts: dict[str, Any]) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    front, body = frontmatter(text)
    meta = front.get("metadata") if isinstance(front.get("metadata"), dict) else {}
    facts["project_dir"] = path.parent.parent.name if path.parent.name == "memory" else ""
    facts["name"] = str(front.get("name") or path.stem)
    facts["description"] = _clip(str(front.get("description") or ""), 300)
    kind = front.get("type") or meta.get("type") or ""
    facts["type"] = str(kind) or ("instructions" if path.name in INSTRUCTION_FILES else "")
    facts["body"] = redact(body)[:4000]
    facts["next"] = [_clip(line, 300) for line in body.splitlines() if NEXT_HINT.search(line)][:6]


def _empty(source: Source) -> dict[str, Any]:
    return {
        "kind": source.kind,
        "path": str(source.path),
        "offset": 0,
        "requests": [],
        "commands": [],
        "files": {},
    }


def _trim(facts: dict[str, Any]) -> None:
    facts["requests"] = facts["requests"][-KEEP_REQUESTS:]
    facts["commands"] = (
        facts["commands"][-KEEP_COMMANDS:] if facts["kind"] != "shell" else facts["commands"]
    )


def sweep(store: Path, sources: list[Source]) -> tuple[list[dict[str, Any]], SweepStats]:
    """Read what changed since the last sweep and return the facts for every source."""
    started = time.time()
    cache = Path(store) / "facts"
    cache.mkdir(parents=True, exist_ok=True)
    stats = SweepStats(seen=len(sources))
    everything = []
    for source in sources:
        stats.by_kind[source.kind] += 1
        target = cache / f"{_key(source.path)}.json"
        try:
            size = source.path.stat().st_size
            mtime = source.path.stat().st_mtime
        except OSError:
            continue
        facts = None
        if target.exists():
            try:
                facts = json.loads(target.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                facts = None
        if facts and facts.get("size") == size and facts.get("mtime") == mtime:
            stats.skipped += 1
            everything.append(facts)
            continue
        appendable = source.kind in ("claude_session", "codex_session")
        if not facts or not appendable or size < facts.get("offset", 0):
            facts = _empty(source)
        try:
            if source.kind == "claude_session":
                facts["offset"] = _claude_facts(source.path, facts["offset"], facts)
            elif source.kind == "codex_session":
                facts["offset"] = _codex_facts(source.path, facts["offset"], facts)
            elif source.kind == "shell":
                _shell_facts(source.path, facts)
            else:
                _memory_facts(source.path, facts)
        except OSError as exc:
            log.warning("sweep_read_failed", path=str(source.path), error=str(exc))
            continue
        _trim(facts)
        facts["size"], facts["mtime"] = size, mtime
        target.write_text(json.dumps(facts), encoding="utf-8")
        stats.read += 1
        everything.append(facts)
    stats.seconds = round(time.time() - started, 2)
    return everything, stats


LEADING_CD = re.compile(r"^\s*cd\s+\S+\s*(?:&&|;)\s*")


def command_shape(command: str) -> str:
    command = LEADING_CD.sub("", command)
    words = command.split()
    if not words:
        return ""
    if words[:2] in (["uv", "run"], ["poetry", "run"], ["pipenv", "run"]) and len(words) > 2:
        words = words[2:]
    elif words[0] in ("sudo", "npx", "uvx") and len(words) > 1:
        words = words[1:]
    if words[0].endswith("python") or words[0].endswith("python3"):
        return " ".join(words[:3])
    return " ".join(words[:2])


def plain(command: str) -> bool:
    command = LEADING_CD.sub("", command)
    return "<<" not in command and "\n" not in command and len(command) <= 160


def _example(examples: dict[str, str], shape: str, command: str) -> None:
    command = LEADING_CD.sub("", command)
    if plain(command) and (shape not in examples or len(command) < len(examples[shape])):
        examples[shape] = command


def _project_of(cwd: str, roots: list[str]) -> str:
    for root in sorted(roots, key=len, reverse=True):
        if cwd == root or cwd.startswith(root.rstrip("/") + "/"):
            return root
    return cwd


def build_profile(facts: list[dict[str, Any]]) -> dict[str, Any]:
    """How the operator works, each project's recent state, and the commands they use."""
    sessions = [
        f for f in facts if f["kind"] in ("claude_session", "codex_session") and f.get("cwd")
    ]
    memories = [f for f in facts if f["kind"] in ("memory", "instructions")]
    shell = [f for f in facts if f["kind"] == "shell"]
    dir_to_cwd = {}
    for f in sessions:
        if f["kind"] == "claude_session":
            dir_to_cwd[Path(f["path"]).parent.name] = f["cwd"]
    roots = sorted({f["cwd"] for f in sessions})
    projects: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "sessions": 0,
            "last": "",
            "requests": [],
            "commands": Counter(),
            "examples": {},
            "files": Counter(),
            "notes": [],
            "next": [],
            "titles": [],
        }
    )
    for f in sessions:
        project = projects[_project_of(f["cwd"], roots)]
        project["sessions"] += 1
        project["last"] = max(project["last"], f.get("last") or "")
        project["requests"] += f["requests"]
        if f.get("title"):
            project["titles"].append([f.get("last") or "", f["title"]])
        for _, command in f["commands"]:
            shape = command_shape(command)
            if shape and plain(command) and shape.split()[0] not in INSPECT:
                project["commands"][shape] += 1
                _example(project["examples"], shape, command)
        project["files"].update(f["files"])
    how: list[str] = []
    for m in memories:
        cwd = dir_to_cwd.get(m.get("project_dir", ""), "")
        if m.get("type") == "feedback" or m.get("type") == "user":
            how.append(f"{m['name']}: {m['description']}" if m.get("description") else m["name"])
        elif m.get("type") == "instructions" or Path(m["path"]).name in INSTRUCTION_FILES:
            how += [
                _clip(re.sub(r"^\s*[-*]\s+", "", line), 240)
                for line in m["body"].splitlines()
                if re.match(r"^\s*[-*] \*\*", line)
            ][:20]
        if cwd:
            project = projects[_project_of(cwd, roots)]
            if m.get("description"):
                project["notes"].append(f"{m['name']}: {m['description']}")
            project["next"] += m.get("next", [])
    commands: Counter = Counter()
    examples: dict[str, str] = {}
    for f in shell + sessions:
        for _, command in f["commands"]:
            shape = command_shape(command)
            if shape and plain(command):
                commands[shape] += 1
                _example(examples, shape, command)
    out_projects = {}
    for root, p in sorted(projects.items(), key=lambda kv: kv[1]["last"], reverse=True):
        requests = sorted(p["requests"], key=lambda r: r[0])[-KEEP_REQUESTS:]
        out_projects[root] = {
            "sessions": p["sessions"],
            "last": p["last"],
            "title": sorted(p["titles"])[-1][1] if p["titles"] else "",
            "recent_requests": list(dict.fromkeys(r[1] for r in reversed(requests)))[:6],
            "commands": [
                [shape, n, p["examples"][shape]] for shape, n in p["commands"].most_common(10)
            ],
            "files": [path for path, _ in p["files"].most_common(10)],
            "notes": list(dict.fromkeys(p["notes"]))[:12],
            "next": list(dict.fromkeys(p["next"]))[:8],
        }
    return {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "how_you_work": list(dict.fromkeys(how))[:40],
        "projects": out_projects,
        "commands": [[shape, n, examples[shape]] for shape, n in commands.most_common(30) if shape],
    }


def project_for(profile: dict[str, Any], cwd: str | Path) -> tuple[str, dict[str, Any]] | None:
    cwd = str(cwd)
    roots = [
        r for r in profile.get("projects", {}) if cwd == r or cwd.startswith(r.rstrip("/") + "/")
    ]
    if not roots:
        return None
    root = max(roots, key=len)
    return root, profile["projects"][root]


def brief(profile: dict[str, Any], cwd: str | Path, budget: int = 4000) -> str:
    """What a model should know about the operator before acting in ``cwd``."""
    parts = []
    if profile.get("how_you_work"):
        parts.append(
            "How the operator works:\n" + "\n".join(f"- {h}" for h in profile["how_you_work"][:15])
        )
    found = project_for(profile, cwd)
    if found:
        root, p = found
        lines = [f"This project ({root}), last active {p['last'][:10]}:"]
        if p["recent_requests"]:
            lines.append(
                "Recent requests, newest first:\n"
                + "\n".join(f"- {r}" for r in p["recent_requests"][:4])
            )
        if p["next"]:
            lines.append("Open threads:\n" + "\n".join(f"- {n}" for n in p["next"][:5]))
        if p["commands"]:
            lines.append(
                "Commands used here:\n" + "\n".join(f"- {c[2]}" for c in p["commands"][:6])
            )
        parts.append("\n".join(lines))
    text = "\n\n".join(parts)
    return text if len(text) <= budget else text[: budget - 3] + "..."


def continuation(profile: dict[str, Any], cwd: str | Path) -> str:
    """Where the operator left off in this project, computed from the profile."""
    found = project_for(profile, cwd)
    if not found:
        return "No earlier sessions found for this directory."
    root, p = found
    lines = [
        f"**Last time in `{root}`** ({p['last'][:16].replace('T', ' ')}, {p['sessions']} sessions)"
    ]
    if p["title"]:
        lines.append(f"Last session: {p['title']}")
    if p["recent_requests"]:
        lines.append("You last asked:\n" + "\n".join(f"- {r}" for r in p["recent_requests"][:3]))
    if p["next"]:
        lines.append("Open threads:\n" + "\n".join(f"- {n}" for n in p["next"][:5]))
    if p["commands"]:
        lines.append(
            "Commands you run here:\n" + "\n".join(f"- `{c[2]}`" for c in p["commands"][:5])
        )
    return "\n\n".join(lines)


def profile_markdown(profile: dict[str, Any]) -> str:
    lines = [
        f"# Operator profile\n\nBuilt {profile['built_at']} from local memory, sessions, history.\n"
    ]
    if profile["how_you_work"]:
        lines.append("## How you work\n\n" + "\n".join(f"- {h}" for h in profile["how_you_work"]))
    lines.append("## Projects")
    for root, p in list(profile["projects"].items())[:15]:
        lines.append(f"\n### {root}\n\nLast active {p['last'][:10]}, {p['sessions']} sessions.")
        if p["recent_requests"]:
            lines.append("\n" + "\n".join(f"- {r}" for r in p["recent_requests"][:3]))
        if p["next"]:
            lines.append("\nOpen:\n" + "\n".join(f"- {n}" for n in p["next"][:4]))
    lines.append(
        "\n## Commands\n\n" + "\n".join(f"- `{c[0]}` x{c[1]}" for c in profile["commands"][:20])
    )
    return "\n".join(lines) + "\n"


def refresh(
    store: Path, home: Path | None = None, extra_roots: tuple[Path, ...] = ()
) -> tuple[dict[str, Any], SweepStats]:
    """Sweep, rebuild the profile, and save it beside the facts."""
    sources = discover(home, extra_roots)
    facts, stats = sweep(store, sources)
    roots = {f["cwd"] for f in facts if f.get("cwd")}
    instruction_sources = [
        Source("instructions", Path(r) / n)
        for r in roots
        for n in INSTRUCTION_FILES
        if (Path(r) / n).is_file()
    ]
    if instruction_sources:
        more, more_stats = sweep(store, instruction_sources)
        facts += more
        stats.seen += more_stats.seen
        stats.read += more_stats.read
        stats.skipped += more_stats.skipped
        stats.by_kind.update(more_stats.by_kind)
    profile = build_profile(facts)
    Path(store).mkdir(parents=True, exist_ok=True)
    (Path(store) / "profile.json").write_text(json.dumps(profile, indent=1), encoding="utf-8")
    (Path(store) / "profile.md").write_text(profile_markdown(profile), encoding="utf-8")
    return profile, stats


def load_profile(store: Path) -> dict[str, Any]:
    path = Path(store) / "profile.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


__all__ = [
    "Source",
    "SweepStats",
    "brief",
    "build_profile",
    "command_shape",
    "continuation",
    "discover",
    "load_profile",
    "profile_markdown",
    "project_for",
    "refresh",
    "sweep",
]
