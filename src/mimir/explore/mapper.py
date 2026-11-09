"""The map of a concept in a repository, by code: where it lives, what it defines, who calls in."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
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
    areas: list[Area] = field(default_factory=list)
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


def role_of(path: str, core: str) -> str:
    if is_test(path):
        return "test"
    if core and (path.startswith(core + "/") or str(PurePosixPath(path).parent) == core):
        return "core"
    for role, pattern in ROLES:
        if pattern.search(path):
            return role
    return "other"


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


def build_map(repo: Repo, words: list[str], *, files_limit: int = 24, names_limit: int = 30) -> Map:
    ref = repo.ref
    result = Map(repo.name, ref.sha, words)
    if not words:
        return result
    files = [f for f in ls_files(ref) if not SKIP.search(f)]
    if repo.subpath:
        files = [f for f in files if f.startswith(repo.subpath.rstrip("/") + "/")]
    allowed = set(files)
    result.manifests = [f for f in files if MANIFESTS.search(f)][:10]
    scores: Counter[str] = Counter()
    hits: dict[str, list[Hit]] = defaultdict(list)
    for word in words:
        for path in files:
            scores[path] += _path_score(path, word)
        counted: Counter[str] = Counter()
        for path, line, text in grep(ref, word, fixed=True, ignore_case=True, limit=4000):
            if path not in allowed:
                continue
            counted[path] += 1
            if len(hits[path]) < 3:
                hits[path].append(Hit(path, line, text))
        for path, count in counted.items():
            scores[path] += min(count, 30)
    ranked = [p for p, s in scores.most_common() if s > 0]
    result.tests = [p for p in ranked if is_test(p)][:8]
    main = [p for p in ranked if not is_test(p)][:files_limit]
    code = [p for p in main if language_of(p)]
    folders: Counter[str] = Counter()
    for path in code:
        folders[str(PurePosixPath(path).parent)] += scores[path]
    named = sorted(
        (f for f in folders if any(PurePosixPath(f).name.lower() == w.lower() for w in words)),
        key=lambda f: (f.count("/"), -folders[f]),
    )
    result.core = named[0] if named else (folders.most_common(1)[0][0] if folders else "")
    texts = {p: show(ref, p) or "" for p in code[:12]}
    names: dict[str, list[str]] = defaultdict(list)
    for path, text in texts.items():
        language = language_of(path)
        if not text or not language:
            continue
        for definition in definitions(text, language):
            if definition.kind in ("function", "type"):
                names[path].append(definition.name)
        for host in HOST.findall(text):
            if not LOCAL_HOSTS.match(host) and host not in result.hosts:
                result.hosts.append(host)
    result.hosts = result.hosts[:6]
    core_names = [
        n
        for p, defined in names.items()
        if role_of(p, result.core) == "core"
        for n in defined
        if len(_base(n)) >= 5 and _base(n) not in GENERIC
    ]
    core_names = list(dict.fromkeys(core_names))[:names_limit]

    package = PurePosixPath(result.core).name.lower()

    def callers(name: str) -> list[Hit]:
        base = _base(name)
        plain = bool(re.fullmatch(r"[A-Z]?[a-z]+", base))
        found = []
        for path, line, text in grep(ref, base, fixed=True, word=True, limit=200):
            lowered = text.lower()
            if plain and package not in lowered and not any(w.lower() in lowered for w in words):
                continue
            if path in allowed and role_of(path, result.core) not in ("core", "test"):
                found.append(Hit(path, line, text))
        return found

    calls: dict[str, list[Hit]] = defaultdict(list)
    with ThreadPoolExecutor(max_workers=8) as pool:
        for found in pool.map(callers, core_names):
            for hit in found:
                if len(calls[hit.path]) < 3 and all(h.line != hit.line for h in calls[hit.path]):
                    calls[hit.path].append(hit)
    grouped: dict[str, Area] = {}
    for path in [*main, *calls]:
        folder = str(PurePosixPath(path).parent)
        role = role_of(path, result.core)
        area = grouped.setdefault(folder, Area(folder, role))
        if path not in area.files:
            area.files.append(path)
            area.score += scores[path] + 3 * len(calls.get(path, []))
            area.hits.extend(hits.get(path, [])[:2])
            area.calls_in.extend(calls.get(path, []))
            area.names.extend(n for n in names.get(path, []) if n not in area.names)
    if result.core in grouped:
        core_area = grouped[result.core]
        core_area.calls_in = [
            h for a in grouped.values() if a is not core_area for h in a.calls_in
        ][:12]
    result.areas = sorted(
        grouped.values(),
        key=lambda a: (ORDER.index(a.role) if a.role in ORDER else len(ORDER), -a.score),
    )[:8]
    return result


__all__ = ["Area", "Hit", "Map", "build_map", "concept_words", "role_of"]
