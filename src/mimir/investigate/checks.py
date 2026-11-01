"""The closed set of checks an investigation runs. Each one is code, each returns a claim."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mimir.agent.procedure import defines, is_test
from mimir.agent.syntax import definitions, language_of
from mimir.investigate.claims import Claim, Source
from mimir.investigate.gitread import grep, log, ls_files, show
from mimir.investigate.repos import Repo

CONTRACT = re.compile(r"(?i)(openapi|swagger|spec3|api[-_]spec)|(^|/)apis?/.*\.(ya?ml|json)$")
CONFIG_FILES = (
    "*.yml",
    "*.yaml",
    "*.json",
    "*.toml",
    "*.ini",
    "*.env",
    "*.cfg",
    "*.conf",
    "*settings*.py",
    "*config*.py",
    "*config*.go",
    "*config*.ts",
    "Dockerfile*",
    "*.tf",
    "*.tfvars",
)
MANIFESTS = (
    "go.mod",
    "pyproject.toml",
    "requirements*.txt",
    "setup.py",
    "setup.cfg",
    "package.json",
    "Cargo.toml",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "Gemfile",
    "Package.swift",
)
SCHEMA_FILES = ("*.sql", "*migration*", "*migrations*", "*alembic*", "*.prisma", "*schema*")
DOCS = re.compile(r"\.(md|rst|txt|adoc)$", re.I)
SQL_INDEX = re.compile(
    r"(?is)create\s+(unique\s+)?index\s+(?:concurrently\s+)?(?:if\s+not\s+exists\s+)?"
    r"([\w.\"]+)?\s*on\s+(?:only\s+)?([\w.\"]+)\s*(?:using\s+\w+\s*)?\(([^)]*)\)"
)
ALEMBIC_INDEX = re.compile(
    r"""(?s)create_index\(\s*(?:op\.f\()?['"]([\w.]+)['"]\)?\s*,\s*['"]([\w.]+)['"]\s*,\s*\[([^\]]*)\]"""
    r"""(.{0,80})"""
)
UNIQUE_CONSTRAINT = re.compile(
    r"(?is)(?:create\s+table\s+(?:if\s+not\s+exists\s+)?([\w.\"]+)|alter\s+table\s+([\w.\"]+))"
    r"[^;]*?unique\s*\(([^)]*)\)"
)


@dataclass(frozen=True, slots=True)
class CheckSpec:
    type: str
    subject: str
    detail: str = ""
    assumed: bool = False
    why: str = ""


def kind_of(path: str) -> str:
    if is_test(path):
        return "test"
    if CONTRACT.search(path) and path.lower().endswith((".yml", ".yaml", ".json")):
        return "contract"
    if DOCS.search(path):
        return "docs"
    if path.endswith(".sql") or "migration" in path.lower() or "alembic" in path.lower():
        return "schema"
    if language_of(path) is None:
        return "config"
    return "code"


def scoped(repo: Repo, patterns: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Pathspecs that keep a search inside the repository's sub-path, when it has one."""
    if not repo.subpath:
        return patterns
    base = repo.subpath.rstrip("/")
    if not patterns:
        return (base,)
    return tuple(f":(glob){base}/**/{pattern}" for pattern in patterns)


def _source(repo: Repo, kind: str, path: str, line: int, text: str) -> Source:
    return Source(kind, repo.name, repo.ref.sha, path, line, text[:200])


def check_symbol(repos: list[Repo], spec: CheckSpec) -> Claim:
    name = spec.subject
    found: list[Source] = []
    uses = 0
    for repo in repos:
        for path, line, text in grep(repo.ref, name, fixed=True, word=True, paths=scoped(repo)):
            if language_of(path) is None:
                continue
            if defines(text, name):
                found.append(_source(repo, kind_of(path), path, line, text))
            elif not is_test(path):
                uses += 1
    production = [s for s in found if s.kind == "code"]
    searched = [r.name for r in repos]
    question = spec.detail or f"`{name}`"
    if not production:
        verdict = "holds" if found else "absent"
        detail = f"`{name}` is defined only in tests" if found else f"nothing defines `{name}`"
        return Claim(question, verdict, detail, "symbol", found, spec.assumed, searched)
    where = ", ".join(sorted({f"{s.repo}:{s.path}" for s in production})[:3])
    return Claim(
        question,
        "holds",
        f"`{name}` is defined in {where} and used {uses} times",
        "symbol",
        production[:4] + [s for s in found if s.kind == "test"][:1],
        spec.assumed,
        searched,
    )


def _container_spans(repo: Repo, name: str) -> list[tuple[str, int, int, str]]:
    spans = []
    for path, _, text in grep(repo.ref, name, fixed=True, word=True, paths=scoped(repo)):
        language = language_of(path)
        if language is None or not defines(text, name) or is_test(path):
            continue
        source = show(repo.ref, path) or ""
        for d in definitions(source, language):
            if d.name == name or d.name.endswith("." + name):
                body = "\n".join(source.splitlines()[d.start - 1 : d.end])
                spans.append((path, d.start, d.end, body))
    return spans


def check_field(repos: list[Repo], spec: CheckSpec) -> Claim:
    container, _, field = spec.subject.partition(".")
    if not field:
        return Claim(
            spec.detail or spec.subject, "unknown", "no field named", "field", assumed=spec.assumed
        )
    searched = []
    for repo in repos:
        for path, start, _, body in _container_spans(repo, container):
            searched.append(f"{repo.name}:{path}")
            pattern = re.compile(
                rf"(?<![\w\[]){re.escape(field)}(?![\w\]])|['\"]{re.escape(field)}['\"]"
            )
            for offset, line in enumerate(body.splitlines()):
                if pattern.search(line):
                    return Claim(
                        spec.detail or f"`{field}` on `{container}`",
                        "holds",
                        f"`{container}` has `{field}`",
                        "field",
                        [_source(repo, "code", path, start + offset, line)],
                        spec.assumed,
                        searched,
                    )
    if not searched:
        return Claim(
            spec.detail or f"`{field}` on `{container}`",
            "unknown",
            f"`{container}` was not found, so `{field}` could not be checked",
            "field",
            assumed=spec.assumed,
            searched=[r.name for r in repos],
        )
    return Claim(
        spec.detail or f"`{field}` on `{container}`",
        "absent",
        f"`{container}` has no `{field}`",
        "field",
        [],
        spec.assumed,
        searched,
    )


def check_literal(repos: list[Repo], spec: CheckSpec) -> Claim:
    text = spec.subject
    sources = []
    for repo in repos:
        for path, line, found in grep(repo.ref, text, fixed=True, limit=60, paths=scoped(repo)):
            sources.append(_source(repo, kind_of(path), path, line, found))
    question = spec.detail or f"`{text}`"
    kinds = sorted({s.kind for s in sources})
    searched = [r.name for r in repos]
    if not sources:
        return Claim(
            question,
            "absent",
            f"`{text}` appears nowhere",
            "literal",
            [],
            spec.assumed,
            [*searched, "code", "tests", "contracts", "config", "docs"],
        )
    by_kind = {k: [s for s in sources if s.kind == k] for k in kinds}
    picked = [group[0] for group in by_kind.values()] + [s for s in sources if s.kind == "code"][
        1:3
    ]
    in_code = "code" in by_kind
    detail = f"`{text}` appears in {', '.join(kinds)}" + (
        "" if in_code else ", not in production code"
    )
    return Claim(
        question,
        "holds" if in_code else "differs",
        detail,
        "literal",
        picked,
        spec.assumed,
        searched,
    )


def _columns(raw: str) -> list[str]:
    cols = []
    for part in raw.split(","):
        word = re.sub(r"['\"`]", "", part).strip().split()[0] if part.strip() else ""
        if word:
            cols.append(word.split(".")[-1].lower())
    return cols


def table_indexes(repos: list[Repo], table: str) -> list[tuple[Source, list[str], bool]]:
    want = table.lower().strip('"').split(".")[-1]
    found = []
    for repo in repos:
        candidates = {
            p
            for p, _, _ in grep(
                repo.ref, want, fixed=True, ignore_case=True, limit=400, paths=scoped(repo)
            )
            if kind_of(p) == "schema" or p.endswith(".sql")
        }
        for path in sorted(candidates):
            text = show(repo.ref, path) or ""
            for match in SQL_INDEX.finditer(text):
                if match.group(3).strip('"').split(".")[-1].lower() == want:
                    line = text[: match.start()].count("\n") + 1
                    found.append(
                        (
                            _source(repo, "schema", path, line, match.group(0)[:160]),
                            _columns(match.group(4)),
                            bool(match.group(1)),
                        )
                    )
            for match in ALEMBIC_INDEX.finditer(text):
                if match.group(2).split(".")[-1].lower() == want:
                    line = text[: match.start()].count("\n") + 1
                    found.append(
                        (
                            _source(repo, "schema", path, line, match.group(0)[:160]),
                            _columns(match.group(3)),
                            "unique=True" in match.group(4),
                        )
                    )
            for match in UNIQUE_CONSTRAINT.finditer(text):
                named = (match.group(1) or match.group(2) or "").strip('"').split(".")[-1].lower()
                if named == want:
                    line = text[: match.start()].count("\n") + 1
                    found.append(
                        (
                            _source(repo, "schema", path, line, "UNIQUE (" + match.group(3) + ")"),
                            _columns(match.group(3)),
                            True,
                        )
                    )
    return found


def check_index(repos: list[Repo], spec: CheckSpec) -> Claim:
    table, _, cols = spec.subject.partition(":")
    wanted = [c.strip().lower() for c in re.split(r"[,+ ]+", cols) if c.strip()]
    indexes = table_indexes(repos, table)
    question = spec.detail or (
        f"an index on `{table}` ({', '.join(wanted)})" if wanted else f"the indexes on `{table}`"
    )
    if not indexes:
        return Claim(
            question,
            "unknown",
            f"no migration or schema file defines indexes on `{table}`",
            "index",
            [],
            spec.assumed,
            [r.name for r in repos],
        )
    listing = "; ".join(f"({', '.join(c)}){' unique' if u else ''}" for _, c, u in indexes[:8])
    if not wanted:
        return Claim(
            question,
            "holds",
            f"`{table}` has indexes {listing}",
            "index",
            [s for s, _, _ in indexes[:6]],
            spec.assumed,
        )
    covering = [(s, c, u) for s, c, u in indexes if set(c[: len(wanted)]) == set(wanted)]
    if covering:
        source, columns, unique = covering[0]
        note = " unique" if unique else ""
        return Claim(
            question,
            "holds",
            f"`{table}` has an index on ({', '.join(columns)}){note}",
            "index",
            [source],
            spec.assumed,
        )
    partial = [(s, c, u) for s, c, u in indexes if c and c[0] in wanted and set(wanted) <= set(c)]
    if partial:
        source, columns, _ = partial[0]
        rest = [w for w in wanted if w != columns[0]]
        return Claim(
            question,
            "differs",
            f"the index on ({', '.join(columns)}) serves `{columns[0]}` and then filters "
            f"{', '.join(rest)} inside it",
            "index",
            [source],
            spec.assumed,
        )
    leading = [(s, c, u) for s, c, u in indexes if c and c[0] in wanted]
    if leading:
        source, columns, _ = leading[0]
        rest = [w for w in wanted if w != columns[0]]
        return Claim(
            question,
            "differs",
            f"the index on ({', '.join(columns)}) serves `{columns[0]}`; "
            f"{', '.join(rest)} is checked on the rows it finds",
            "index",
            [source],
            spec.assumed,
        )
    return Claim(
        question,
        "absent",
        f"no index on `{table}` leads with {', '.join(wanted)}; it has {listing}",
        "index",
        [s for s, _, _ in indexes[:3]],
        spec.assumed,
        ["schema files", "migrations"],
    )


def check_config(repos: list[Repo], spec: CheckSpec) -> Claim:
    key = spec.subject
    sources = []
    for repo in repos:
        for path, line, text in grep(
            repo.ref, key, fixed=True, word=True, paths=scoped(repo, CONFIG_FILES), limit=40
        ):
            sources.append(_source(repo, "config", path, line, text))
    question = spec.detail or f"the setting `{key}`"
    if not sources:
        return Claim(
            question,
            "absent",
            f"no configuration mentions `{key}`",
            "config",
            [],
            spec.assumed,
            [r.name for r in repos],
        )
    return Claim(
        question,
        "holds",
        f"`{key}` is configured in "
        + ", ".join(sorted({f"{s.repo}:{s.path}" for s in sources})[:3]),
        "config",
        sources[:4],
        spec.assumed,
    )


def check_dependency(repos: list[Repo], spec: CheckSpec) -> Claim:
    name = spec.subject
    sources = []
    for repo in repos:
        for path, line, text in grep(
            repo.ref, re.escape(name), paths=scoped(repo, MANIFESTS), ignore_case=True, limit=20
        ):
            sources.append(_source(repo, "manifest", path, line, text))
    question = spec.detail or f"a dependency on `{name}`"
    if not sources:
        return Claim(
            question,
            "absent",
            f"no manifest depends on `{name}`",
            "dependency",
            [],
            spec.assumed,
            [r.name for r in repos],
        )
    return Claim(
        question,
        "holds",
        f"`{name}` is a dependency of " + ", ".join(sorted({s.repo for s in sources})),
        "dependency",
        sources[:4],
        spec.assumed,
    )


def check_pattern(repos: list[Repo], spec: CheckSpec) -> Claim:
    words = [w for w in re.split(r"[,|]+", spec.subject) if w.strip()]
    expression = "|".join(re.escape(w.strip()) for w in words)
    ranked: list[tuple[int, Source]] = []
    for repo in repos:
        per_file: dict[str, tuple[set[str], int, str]] = {}
        for path, line, text in grep(
            repo.ref, expression, ignore_case=True, limit=400, paths=scoped(repo)
        ):
            if language_of(path) is None or is_test(path):
                continue
            seen, first, sample = per_file.get(path, (set(), line, text))
            seen |= {w.strip().lower() for w in words if w.strip().lower() in text.lower()}
            per_file[path] = (seen, first, sample)
        for path, (seen, line, text) in per_file.items():
            ranked.append((len(seen), _source(repo, "code", path, line, text)))
    ranked.sort(key=lambda item: -item[0])
    question = spec.detail or f"existing code for {', '.join(words)}"
    best = [s for n, s in ranked if n == ranked[0][0]][:5] if ranked else []
    if not best:
        return Claim(
            question,
            "absent",
            f"no code mentions {', '.join(words)}",
            "pattern",
            [],
            spec.assumed,
            [r.name for r in repos],
        )
    return Claim(
        question,
        "holds",
        f"closest existing code for {', '.join(words)}",
        "pattern",
        best,
        spec.assumed,
    )


def check_repo(repos: list[Repo], spec: CheckSpec) -> Claim:
    repo = next((r for r in repos if r.name == spec.subject), None)
    if repo is None:
        return Claim(
            f"the repository `{spec.subject}`",
            "absent",
            f"no repository named `{spec.subject}` on this machine",
            "repo",
            assumed=spec.assumed,
        )
    source = Source("repo", repo.name, repo.ref.sha, "README.md")
    if repo.deprecated:
        target = f", moved to `{repo.moved_to}`" if repo.moved_to else ""
        return Claim(
            f"`{repo.name}` is where this lives",
            "differs",
            f"`{repo.name}` is deprecated{target}",
            "repo",
            [source],
            spec.assumed,
        )
    return Claim(
        f"`{repo.name}` is where this lives",
        "holds",
        f"`{repo.name}` is live at {repo.ref.ref}",
        "repo",
        [source],
        spec.assumed,
    )


def check_history(repos: list[Repo], spec: CheckSpec) -> Claim:
    sources = []
    for repo in repos:
        paths = [
            p for p in ls_files(repo.ref) if p == spec.subject or p.endswith("/" + spec.subject)
        ]
        for path in paths[:1]:
            for entry in log(repo.ref, path, 5):
                sources.append(
                    Source(
                        "history",
                        repo.name,
                        entry["sha"],
                        path,
                        0,
                        f"{entry['date']} {entry['author']}: {entry['subject']}",
                    )
                )
    if not sources:
        return Claim(
            f"the history of `{spec.subject}`",
            "unknown",
            "no such file",
            "history",
            assumed=spec.assumed,
        )
    return Claim(
        f"the history of `{spec.subject}`",
        "holds",
        f"last changed {sources[0].excerpt}",
        "history",
        sources,
        spec.assumed,
    )


CHECKS: dict[str, tuple[Callable[[list[Repo], CheckSpec], Claim], str]] = {
    "symbol": (check_symbol, "a function, method, type or constant by name"),
    "field": (check_field, "a field on a type or model, as Type.field"),
    "literal": (check_literal, "an exact string: a route, a query parameter, an error text"),
    "index": (check_index, "database indexes on a table, as table or table:col1,col2"),
    "config": (check_config, "a configuration key or setting"),
    "dependency": (check_dependency, "a package in a manifest"),
    "pattern": (check_pattern, "existing code for a concept, as comma-separated words"),
    "repo": (check_repo, "whether a named repository is live or moved"),
    "history": (check_history, "recent commits to a file"),
}


def run_check(repos: list[Repo], spec: CheckSpec) -> Claim:
    function, _ = CHECKS[spec.type]
    try:
        claim = function(repos, spec)
        if spec.type == "symbol" and claim.verdict == "absent":
            text = check_literal(repos, spec)
            if text.verdict != "absent":
                text.check = "symbol"
                text.detail = (
                    f"`{spec.subject}` is not defined as a name, but "
                    + text.detail.split("` ", 1)[-1]
                )
                return text
        return claim
    except Exception as exc:  # noqa: BLE001
        return Claim(
            spec.detail or spec.subject,
            "unknown",
            f"the check failed: {exc}",
            spec.type,
            assumed=spec.assumed,
        )


def describe_checks() -> list[dict[str, Any]]:
    return [{"type": name, "for": text} for name, (_, text) in CHECKS.items()]


__all__ = ["CHECKS", "CheckSpec", "describe_checks", "kind_of", "run_check", "table_indexes"]
