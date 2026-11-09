"""The map of a concept in a repository, by code: where it lives, what it defines, who calls in."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import PurePosixPath
from typing import Any

from mimir.agent.procedure import is_test
from mimir.agent.syntax import definitions, language_of
from mimir.investigate.gitread import grep, ls_files, show
from mimir.investigate.repos import Repo

STOP = frozenset(
    [
        "a",
        "about",
        "across",
        "actually",
        "after",
        "all",
        "also",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "before",
        "between",
        "by",
        "can",
        "code",
        "could",
        "currently",
        "did",
        "do",
        "does",
        "doing",
        "during",
        "each",
        "end",
        "entire",
        "every",
        "everything",
        "exactly",
        "explain",
        "feature",
        "find",
        "flow",
        "flows",
        "for",
        "from",
        "get",
        "gets",
        "handle",
        "handled",
        "handles",
        "handling",
        "happen",
        "happens",
        "how",
        "implemented",
        "implementation",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "like",
        "logic",
        "look",
        "map",
        "me",
        "more",
        "most",
        "new",
        "now",
        "of",
        "old",
        "on",
        "only",
        "or",
        "other",
        "our",
        "out",
        "part",
        "parts",
        "please",
        "process",
        "repo",
        "repository",
        "same",
        "service",
        "services",
        "set",
        "sets",
        "should",
        "show",
        "some",
        "step",
        "steps",
        "still",
        "system",
        "tell",
        "than",
        "that",
        "the",
        "then",
        "there",
        "these",
        "this",
        "those",
        "through",
        "to",
        "today",
        "trace",
        "understand",
        "up",
        "us",
        "use",
        "used",
        "uses",
        "via",
        "walk",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whole",
        "why",
        "will",
        "with",
        "within",
        "without",
        "work",
        "working",
        "works",
        "would",
        "end-to-end",
    ]
)
GENERIC = frozenset(
    [
        "String",
        "Error",
        "Close",
        "Init",
        "Start",
        "Stop",
        "Run",
        "New",
        "Get",
        "Set",
        "Handle",
        "Update",
        "Delete",
        "Create",
        "List",
        "main",
        "init",
        "__init__",
        "setUp",
        "tearDown",
        "ServeHTTP",
        "Validate",
        "Reset",
        "Len",
        "Less",
        "Swap",
        "Read",
        "Write",
        "MarshalJSON",
        "UnmarshalJSON",
        "Scan",
        "Value",
        "Valid",
        "Step",
        "test",
    ]
)
SKIP = re.compile(
    r"(^|/)(vendor|node_modules|dist|build|third_party|\.git|testdata|fixtures?)/"
    r"|\.(lock|sum|min\.js|svg|png|jpe?g|gif|ico|pdf|pb\.go|snap)$|_pb2(_grpc)?\.py$"
)
ROLES = (
    ("docs", re.compile(r"\.(md|rst|txt|adoc)$")),
    ("config", re.compile(r"\.(ya?ml|toml|ini|env|cfg)$")),
    ("entry", re.compile(r"(^|/)(cmd|bin)/|(^|/)main\.\w+$|(^|/)(__main__|manage|wsgi|asgi)\.py$")),
    (
        "http",
        re.compile(
            r"(^|/)(http|api|handlers?|routes?|routers?|controllers?|views|endpoints?|rest|grpc|server)(/|_|\.|$)"
        ),
    ),
    (
        "worker",
        re.compile(
            r"(^|/)(workers?|jobs?|cron|consumers?|queues?|tasks?|schedul\w*|fsm|events?|listeners?)(/|_|\.|$)"
        ),
    ),
    (
        "client",
        re.compile(r"(^|/)(clients?|integrations?|sdk|adapters?|gateways?|external)(/|_|\.|$)"),
    ),
    (
        "storage",
        re.compile(
            r"(^|/)(db|database|storage|stores?|repository|repositories|models?|migrations?|schema|sql|dao)(/|_|\.|$)|\.sql$"
        ),
    ),
)
ORDER = ("entry", "http", "worker", "core", "client", "storage", "config", "docs", "other")
MANIFESTS = re.compile(
    r"(^|/)(k8s|kubernetes|helm|charts?|deploy(ment)?s?|manifests?|kustomize)/|(^|/)Dockerfile|skaffold\.ya?ml|kustomization\.ya?ml"
)
HOST = re.compile(r"https?://([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
LOCAL_HOSTS = re.compile(
    r"^(localhost|127\.|0\.0\.0\.0|example\.|.*\.local$|.*\.internal$|.*\.svc)"
)
WORD = re.compile(r"`([^`]+)`|[A-Za-z_][A-Za-z0-9_-]{2,}")


@dataclass(slots=True)
class Hit:
    path: str
    line: int
    text: str
    name: str = ""
    caller: str = ""
    kind: str = ""

    def render(self) -> str:
        return f"{self.path}:{self.line}: {self.text[:160]}"


@dataclass(slots=True)
class Area:
    folder: str
    role: str
    score: int = 0
    files: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    hits: list[Hit] = field(default_factory=list)
    calls_in: list[Hit] = field(default_factory=list)

    def brief(self, limit: int = 2600) -> str:
        lines = [f"Area {self.folder or '.'} ({self.role})", "Files: " + ", ".join(self.files[:10])]
        if self.names:
            lines.append("Defines: " + ", ".join(self.names[:30]))
        if self.calls_in:
            lines.append("Called from outside:")
            lines += [f"  {h.render()}" for h in self.calls_in[:8]]
        if self.hits:
            lines.append("Lines that mention the concept:")
            lines += [f"  {h.render()}" for h in self.hits[:8]]
        return "\n".join(lines)[:limit]

    def as_dict(self) -> dict[str, Any]:
        return {
            "folder": self.folder,
            "role": self.role,
            "score": self.score,
            "files": self.files,
            "names": self.names,
            "calls_in": [h.render() for h in self.calls_in],
        }


@dataclass(slots=True)
class Map:
    repo: str
    sha: str
    words: list[str]
    core: str = ""
    core_files: list[str] = field(default_factory=list)
    areas: list[Area] = field(default_factory=list)
    defines: list[Hit] = field(default_factory=list)
    calls: list[Hit] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    hosts: list[str] = field(default_factory=list)
    manifests: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.areas

    def summary(self) -> str:
        parts = [f"{self.repo}: concept {', '.join(self.words)}; core {self.core or 'none found'}"]
        parts += [
            f"{a.role} {a.folder} ({', '.join(PurePosixPath(f).name for f in a.files[:4])})"
            for a in self.areas
        ]
        if self.hosts:
            parts.append("talks to " + ", ".join(self.hosts))
        if self.manifests:
            parts.append("deploy files: " + ", ".join(self.manifests[:3]))
        return "; ".join(parts)

    def as_dict(self) -> dict[str, Any]:
        return {
            "repo": self.repo,
            "sha": self.sha,
            "words": self.words,
            "core": self.core,
            "areas": [a.as_dict() for a in self.areas],
            "tests": self.tests,
            "hosts": self.hosts,
            "manifests": self.manifests,
        }


def concept_words(question: str, repo_names: Sequence[str] = (), limit: int = 3) -> list[str]:
    """The words a question is about: not filler, not the repository's own name."""
    excluded = {part for name in repo_names for part in re.split(r"[-_/]", name.lower())}
    words: list[str] = []
    for match in WORD.finditer(question):
        word = match.group(1) or match.group(0)
        lowered = word.lower().strip("-")
        if lowered in STOP or lowered in excluded or lowered in (n.lower() for n in repo_names):
            continue
        if len(lowered) < 4 and not match.group(1):
            continue
        if word not in words:
            words.append(word.strip("-"))
    words.sort(key=lambda w: (not (w[0].isupper() or "_" in w), 0))
    return words[:limit]


def role_of(path: str, core: str, core_files: frozenset[str] = frozenset()) -> str:
    if is_test(path):
        return "test"
    if core_files:
        if path in core_files:
            return "core"
    elif core and (path.startswith(core + "/") or str(PurePosixPath(path).parent) == core):
        return "core"
    tail = "/" + "/".join(path.split("/")[-2:])
    for role, pattern in ROLES:
        if pattern.search(path if role == "entry" else tail):
            return role
    return "other"


def stem(word: str) -> str:
    lowered = word.lower()
    if len(lowered) > 4 and lowered.endswith("ies"):
        return word[:-3] + "y"
    if len(lowered) > 4 and lowered.endswith("s") and not lowered.endswith("ss"):
        return word[:-1]
    return word


def _path_score(path: str, word: str) -> int:
    lowered = word.lower()
    parts = path.lower().split("/")
    score = 0
    for folder in parts[:-1]:
        if folder == lowered:
            score += 10
        elif lowered in folder:
            score += 6
    if lowered in parts[-1]:
        score += 6
    return score


def _base(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def build_map(
    repo: Repo, words: list[str], *, files_limit: int = 24, names_limit: int = 30, broad: int = 8
) -> Map:
    ref = repo.ref
    result = Map(repo.name, ref.sha, words)
    if not words:
        return result
    stems = [stem(w) for w in words]
    files = [f for f in ls_files(ref) if not SKIP.search(f)]
    if repo.subpath:
        files = [f for f in files if f.startswith(repo.subpath.rstrip("/") + "/")]
    allowed = set(files)
    result.manifests = [f for f in files if MANIFESTS.search(f)][:10]
    scores: Counter[str] = Counter()
    hits: dict[str, list[Hit]] = defaultdict(list)

    def count(pattern: str, fixed: bool, weight: int, cap: int) -> None:
        counted: Counter[str] = Counter()
        for path, line, text in grep(ref, pattern, fixed=fixed, ignore_case=True, limit=4000):
            if path not in allowed:
                continue
            counted[path] += 1
            if len(hits[path]) < 3 and all(h.line != line for h in hits[path]):
                hits[path].append(Hit(path, line, text))
        for path, n in counted.items():
            scores[path] += min(n * weight, cap)

    for word in stems:
        for path in files:
            scores[path] += _path_score(path, word)
        count(word, True, 1, 30)
    for first, second in pairwise(stems):
        joined = f"{re.escape(first)}[_ -]?{re.escape(second)}"
        count(joined, False, 3, 45)
        for path in files:
            if re.search(joined, path, re.I):
                scores[path] += 12
    ranked = [p for p, s in scores.most_common() if s > 0]
    result.tests = [p for p in ranked if is_test(p)][:8]
    main = [p for p in ranked if not is_test(p)][:files_limit]
    code = [p for p in main if language_of(p)]
    folders: Counter[str] = Counter()
    for path in code:
        folders[str(PurePosixPath(path).parent)] += scores[path]
    named = sorted(
        (
            f
            for f in folders
            if any(
                PurePosixPath(f).name.lower() in (w.lower(), s.lower())
                for w, s in zip(words, stems, strict=True)
            )
        ),
        key=lambda f: (f.count("/"), -folders[f]),
    )
    result.core = named[0] if named else (folders.most_common(1)[0][0] if folders else "")
    core_files: frozenset[str] = frozenset()
    if result.core and not named:
        siblings = [
            f
            for f in files
            if str(PurePosixPath(f).parent) == result.core and language_of(f) and not is_test(f)
        ]
        if len(siblings) > broad:
            core_files = frozenset(code[:2])
    result.core_files = sorted(core_files)
    texts = {p: show(ref, p) or "" for p in code[:12]}
    defined: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for path, text in texts.items():
        language = language_of(path)
        if not text or not language:
            continue
        rows = text.splitlines()
        for definition in definitions(text, language):
            if definition.kind in ("function", "type"):
                defined[path].append((definition.name, definition.kind))
                if role_of(
                    path, result.core, core_files
                ) == "core" and 1 <= definition.start <= len(rows):
                    result.defines.append(
                        Hit(
                            path,
                            definition.start,
                            rows[definition.start - 1].strip()[:200],
                            definition.name,
                            kind=definition.kind,
                        )
                    )
        for host in HOST.findall(text):
            if not LOCAL_HOSTS.match(host) and host not in result.hosts:
                result.hosts.append(host)
    result.hosts = result.hosts[:6]
    names = {p: [n for n, _ in d] for p, d in defined.items()}

    def wanted(name: str) -> bool:
        return len(_base(name)) >= 5 and _base(name) not in GENERIC

    def leading(path: str) -> list[str]:
        concept = [n for n, _ in defined[path] if any(s.lower() in n.lower() for s in stems)]
        if concept:
            return [n for n in dict.fromkeys(concept) if wanted(n)][:8]
        public = [n for n, k in defined[path] if not _base(n).startswith("_")]
        return [n for n in dict.fromkeys(public) if wanted(n)][:3]

    kinds = {n: k for d in defined.values() for n, k in d}

    def relevance(name: str) -> int:
        return 0 if any(s.lower() in name.lower() for s in stems) else 1

    sources: dict[str, str] = {}
    core_names = [
        (name, path)
        for path in defined
        if role_of(path, result.core, core_files) == "core"
        for name in names[path]
        if wanted(name)
    ]
    for name, path in sorted(core_names, key=lambda item: relevance(item[0]))[:names_limit]:
        sources.setdefault(name, path)
    for path in code[:6]:
        for name in leading(path):
            sources.setdefault(name, path)
    package = PurePosixPath(result.core).name.lower()

    def callers(item: tuple[str, str]) -> list[Hit]:
        name, home = item
        base = _base(name)
        plain = bool(re.fullmatch(r"[A-Z]?[a-z]+", base))
        prefix = kinds.get(name) == "type" and len(base) >= 10
        found = []
        for path, line, text in grep(ref, base, fixed=True, word=not prefix, limit=200):
            lowered = text.lower()
            if plain and package not in lowered and not any(s.lower() in lowered for s in stems):
                continue
            if path == home or path not in allowed:
                continue
            if prefix and not re.search(rf"(?<![\w]){re.escape(base)}", text):
                continue
            if role_of(path, result.core, core_files) in ("core", "test"):
                continue
            found.append(Hit(path, line, text, base))
        return found

    calls: dict[str, list[Hit]] = defaultdict(list)
    with ThreadPoolExecutor(max_workers=8) as pool:
        for found in pool.map(callers, list(sources.items())):
            for hit in found:
                if len(calls[hit.path]) < 3 and all(h.line != hit.line for h in calls[hit.path]):
                    calls[hit.path].append(hit)
    for path, found in calls.items():
        text = show(ref, path) or ""
        language = language_of(path)
        spans = definitions(text, language) if text and language else []
        for hit in found:
            around = [d for d in spans if d.start <= hit.line <= d.end and d.kind == "function"]
            if around:
                hit.caller = min(around, key=lambda d: d.end - d.start).name
    result.calls = sorted(
        (h for found in calls.values() for h in found),
        key=lambda h: (
            ORDER.index(role_of(h.path, result.core, core_files))
            if role_of(h.path, result.core, core_files) in ORDER
            else len(ORDER),
            relevance(h.name),
        ),
    )
    result.defines.sort(key=lambda h: (h.path, relevance(h.name), h.line))
    grouped: dict[str, Area] = {}
    for path in [*main, *calls]:
        role = role_of(path, result.core, core_files)
        folder = str(PurePosixPath(path).parent)
        key = "+".join(sorted(core_files)) if role == "core" and core_files else folder
        area = grouped.setdefault(key, Area(key, role))
        if path not in area.files:
            area.files.append(path)
            area.score += scores[path] + 3 * len(calls.get(path, []))
            area.hits.extend(hits.get(path, [])[:2])
            area.calls_in.extend(calls.get(path, []))
            area.names.extend(n for n in names.get(path, []) if n not in area.names)
    core_key = "+".join(sorted(core_files)) if core_files else result.core
    if core_key in grouped:
        core_area = grouped[core_key]
        core_area.calls_in = [
            h for a in grouped.values() if a is not core_area for h in a.calls_in
        ][:12]
    relevant = sorted(grouped.values(), key=lambda a: -a.score)[:8]
    result.areas = sorted(
        relevant, key=lambda a: (ORDER.index(a.role) if a.role in ORDER else len(ORDER), -a.score)
    )
    return result


__all__ = ["Area", "Hit", "Map", "build_map", "concept_words", "role_of"]
