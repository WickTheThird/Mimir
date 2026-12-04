"""A coding task as a fixed procedure: locate, reproduce, change, check, repair, stop."""

from __future__ import annotations

import ast
import asyncio
import builtins
import difflib
import itertools
import json
import keyword
import os
import re
import shutil
import subprocess
import symtable
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from mimir.agent.syntax import LANGUAGES, fingerprint, language_of
from mimir.agent.syntax import definitions as syntax_definitions
from mimir.agent.syntax import errors as syntax_problems
from mimir.agent.syntax import parse as syntax_parse
from mimir.decide import Choice, decide_async
from mimir.llm.base import GenerationOptions, LLMMessage, ModelError
from mimir.logging import get_logger
from mimir.tools.code import find_span, reindent, scrubbed_env
from mimir.worktree.manager import home_for

log = get_logger(__name__)

MAX_ROUNDS = 3
SAMPLES = (("symbol", 0.0), ("replace", 0.0), ("symbol", 0.7))
MAX_FILES = 6
LINE_BUDGET = 700
WHOLE_FILE_LINES = 260
EXCERPT_CHARS = 2400
SOURCE_SUFFIXES = tuple(s for s in LANGUAGES if s != ".sh")

TEST_PATH = re.compile(
    r"(^|/)(tests?|spec|__tests__)/|(^|/)test_[^/]*$|_test\.\w+$|\.(test|spec)\.\w+$"
)
FRAME = re.compile(
    r'File "([^"]+)", line (\d+)|(?<![\w/.-])([\w./-]+\.(?:py|go|ts|tsx|js|rb|rs)):(\d+)'
)
PATH_WORD = re.compile(r"(?<![\w/.-])([\w/.-]+\.(?:py|go|ts|tsx|js|rb|rs|java|kt))\b")
COMPILE_ERROR = re.compile(
    r"^\s*(?:# \S+\s+)?([\w./-]+\.(?:go|rs|ts|tsx|java|kt|swift)):\d+(?::\d+)?:", re.M
)
BUILD_FAILED = re.compile(r"^FAIL\s+(\S+)\s+\[(?:build|setup) failed\]", re.M)
FAILED = re.compile(
    r"^(?:FAILED|ERROR) (\S+)|^\s*--- FAIL: (\S+)|^test (\S+) \.\.\. FAILED|^not ok \d+ - (.+)$",
    re.M,
)
RENAME = re.compile(r"\brename\s+`?([A-Za-z_]\w*)`?\s+(?:to|as|into)\s+`?([A-Za-z_]\w*)`?", re.I)
REMOVE = re.compile(
    r"\b(?:remove|delete|drop)\s+(?:the\s+)?(?:deprecated\s+|unused\s+|old\s+|legacy\s+)?"
    r"`?([A-Za-z_]\w*)`?(?:\s+(?:function|method|class|helper|constant))?",
    re.I,
)
IDENT = re.compile(
    r"`([A-Za-z_]\w*)`|\b([A-Za-z_][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)\b"
    r"|\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+)\b|\b([a-z]+(?:[A-Z][a-z0-9]*)+)\b"
    r"|\b([a-z_]\w*)\(|\b([A-Z][A-Z0-9]{4,})\b"
)
KNOWN = frozenset(dir(builtins)) | frozenset(keyword.kwlist)
STOP = frozenset(
    re.findall(
        r"\w+",
        """
about after again also always another before being below between both cannot change
could default does done each even every fails fixes from have here instead into just
like make might more most must need never only other over same should since some still
such than that their them then there these they this those through under until using
very want were what when where which while will with without would your code function
file files test tests bug returns return comes show shows instead print prints
added adding the and for are but not you all any can had has her his its one our out
say says said get got let put see set use was who why how now new may yes per own
""",
    )
)
WITH_TESTS = re.compile(r"\b(?:and|with|plus|including)\s+(?:its|their|the)?\s*tests?\b", re.I)

EDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "edits": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "find": {"type": "string"},
                    "replace": {"type": "string"},
                },
                "required": ["path", "find", "replace"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["edits"],
    "additionalProperties": False,
}

SYSTEM = """You change code so it does what the task asks.

You are shown the task, what the tests say, and the files you may edit.
Reply with JSON: {"edits": [{"path": ..., "find": ..., "replace": ...}]}.

Each edit replaces one snippet. `find` is copied character for character
from the file as shown, indentation included, two to six lines long so it
occurs once. `replace` is what goes there instead, whole and runnable.
To add code, put the line it goes after in `find` and repeat that line at
the start of `replace`. To create a new file, give its path and an empty
`find`.

Change only what the task needs. Keep the file's style. Failing tests the
task points at are the specification: make the code satisfy them, never
edit them. Write real code, never placeholders."""

SYMBOL_SYSTEM = """You change code so it does what the task asks.

You are shown the task, what the tests say, and the files you may edit.
Reply with JSON: {"changes": [{"target": ..., "code": ...}]}.

A target names one function, class, method, constant or import block in
a file, from the list you are given. `code` is the complete new source of
that target, written as it should appear in the file. Replacing a class
means giving the whole class. To add new code after everything in a file,
use that file's `<end>` target. To add an import, give the file's whole
`<imports>` block with the new line in it.

Change only what the task needs. Keep the file's style. Failing tests the
task points at are the specification: make the code satisfy them, never
edit them. Write real code, never placeholders."""


@dataclass(slots=True)
class TestRun:
    passed: bool | None
    failing: list[str]
    output: str
    command: str
    seconds: float = 0.0


@dataclass(slots=True)
class Report:
    outcome: str = "blocked"
    reason: str = ""
    method: str = ""
    rounds: int = 0
    files: list[str] = field(default_factory=list)
    failing_before: list[str] = field(default_factory=list)
    failing_after: list[str] = field(default_factory=list)
    stages: list[dict[str, Any]] = field(default_factory=list)
    test_command: str = ""
    listener: Callable[[dict[str, Any]], None] | None = field(default=None, repr=False)

    def stage(self, name: str, started: float, **detail: Any) -> None:
        entry = {"stage": name, "seconds": round(time.time() - started, 1), **detail}
        self.stages.append(entry)
        if self.listener is not None:
            self.listener(entry)

    def as_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self) if f.name != "listener"}

    def markdown(self) -> str:
        head = {"done": "Done", "already_done": "Already done", "blocked": "Blocked"}[self.outcome]
        lines = [f"**{head}.** {self.reason}".rstrip()]
        if self.files:
            lines.append("Changed: " + ", ".join(f"`{f}`" for f in self.files))
        if self.test_command:
            before, after = len(self.failing_before), len(self.failing_after)
            lines.append(
                f"Tests: {before} failing before, {after} failing after (`{self.test_command}`)"
            )
        if self.failing_after:
            lines.append("Still failing: " + ", ".join(f"`{t}`" for t in self.failing_after[:6]))
        return "\n\n".join(lines)


def describe_stage(entry: dict[str, Any]) -> str:
    name = entry.get("stage")
    attempt = f"Attempt {entry.get('round')}.{int(entry.get('sample', 0)) + 1}"
    if name == "reproduce":
        if entry.get("passed") is None and not entry.get("failing"):
            return "Ran the tests: none could run"
        failing = entry.get("failing", 0)
        return f"Ran the tests: {failing} failing" if failing else "Ran the tests: all pass"
    if name == "rename":
        return f"Renamed by code in {len(entry.get('files', []))} files"
    if name == "remove":
        problem = entry.get("problem")
        return f"Removed by code from {len(entry.get('files', []))} files" + (
            f" ({problem})" if problem else ""
        )
    if name == "locate":
        return "Found the code: " + (", ".join(entry.get("editable", [])) or "nothing yet")
    if name == "update_assertions":
        return f"Updated {len(entry.get('updates', []))} assertions of the old behaviour, " + (
            "tests pass" if entry.get("passed") else f"{entry.get('failing', 0)} tests failing"
        )
    if name == "already_done":
        return "Checked whether it is already done: " + ("yes" if entry.get("verdict") else "no")
    if name == "edit":
        problems = entry.get("problems") or [entry.get("error", "no usable edit")]
        return f"{attempt}: no usable edit ({str(problems[0])[:90]})"
    if name == "check":
        changed = ", ".join(entry.get("changed", []))
        if entry.get("passed") and not entry.get("undefined"):
            return f"{attempt}: changed {changed}, tests pass"
        return f"{attempt}: changed {changed}, {entry.get('failing', 0)} tests failing"
    return str(name)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    ).stdout


def tracked_files(root: Path) -> list[str]:
    listed = _git(root, "ls-files", "--cached", "--others", "--exclude-standard").splitlines()
    return [p for p in listed if p.endswith(SOURCE_SUFFIXES) and (root / p).is_file()]


def is_test(path: str) -> bool:
    return bool(TEST_PATH.search(path))


def detect_test_command(root: Path) -> str:
    if (root / "go.mod").exists():
        return "go test ./..."
    if (root / "Cargo.toml").exists():
        return "cargo test -q"
    package = root / "package.json"
    if package.exists() and '"test"' in package.read_text(encoding="utf-8", errors="replace"):
        return "npm test --silent"
    markers = ("pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", "conftest.py")
    if any((root / m).exists() for m in markers) or (root / "tests").is_dir():
        return "python -m pytest -q -p no:cacheprovider"
    if (root / "pom.xml").exists():
        return "mvn -q test"
    if (root / "build.gradle").exists() or (root / "build.gradle.kts").exists():
        return "gradle test -q"
    if (root / "Package.swift").exists():
        return "swift test"
    makefile = root / "Makefile"
    if makefile.exists() and re.search(r"(?m)^test:", makefile.read_text(errors="replace")):
        return "make test"
    return ""


def python_for(root: Path, source_root: Path | None = None) -> str:
    for base in (root, source_root):
        if base is not None and (Path(base) / ".venv" / "bin" / "python").exists():
            return str(Path(base) / ".venv" / "bin" / "python")
    return sys.executable


def run_suite(
    root: Path,
    command: str,
    python: str,
    timeout: int = 600,
    extra_env: dict[str, str] | None = None,
) -> TestRun:
    started = time.time()
    cmd = re.sub(r"^python3?(?=\s)", python, command.strip())
    env = {**scrubbed_env(root), **(extra_env or {})}
    paths = [str(root)] + ([str(root / "src")] if (root / "src").is_dir() else [])
    env["PYTHONPATH"] = ":".join(paths)
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return TestRun(None, [], f"tests exceeded {timeout}s", cmd, round(time.time() - started, 1))
    output = (proc.stdout or "") + (proc.stderr or "")
    failing = sorted({next(g for g in groups if g) for groups in FAILED.findall(output)})
    passed = None if proc.returncode in (4, 5, 127) else proc.returncode == 0
    if passed is False:
        failing += [f"build:{pkg}" for pkg in BUILD_FAILED.findall(output)]
        if not failing:
            failing = ["(the run failed before any test reported)"]
    return TestRun(passed, failing, output, cmd, round(time.time() - started, 1))


def failure_excerpt(output: str, limit: int = EXCERPT_CHARS) -> str:
    keep = []
    for line in output.splitlines():
        if (
            re.match(r"^_{3,} .+ _{3,}$", line)
            or line.startswith(("E ", ">"))
            or re.match(r"^\S+\.\w+:\d+:", line)
            or line.startswith(("FAILED", "ERROR", "--- FAIL"))
            or "Error" in line[:40]
        ):
            keep.append(line.rstrip())
    text = "\n".join(dict.fromkeys(keep)) if keep else "\n".join(output.splitlines()[-40:])
    return text[-limit:]


ASSERTION = re.compile(r"^E\s+(?:AssertionError: )?assert (.+?) (==|!=|not in|in) (.+)$")
WHERE = re.compile(r"^E\s+[+-]?\s*where (.+?) = (.+)$")


def _literal(text: str) -> Any:
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text


def expectation_gaps(output: str, limit: int = 6) -> list[str]:
    gaps: list[str] = []
    lines = output.splitlines()
    for index, line in enumerate(lines):
        match = ASSERTION.match(line)
        if not match:
            continue
        left, op, right = match.group(1), match.group(2), match.group(3)
        called = next(
            (
                w.group(2)
                for w in map(WHERE.match, lines[index + 1 : index + 4])
                if w and w.group(1) == left
            ),
            None,
        )
        if op == "in":
            needle, haystack = _literal(left), _literal(right)
            if isinstance(needle, str) and isinstance(haystack, str):
                close = difflib.get_close_matches(needle.strip(), haystack.splitlines(), 1, 0.4)
                nearest = f"; the closest line is {close[0]!r}" if close else ""
                gaps.append(f"expected the output to contain {needle!r}{nearest}")
                continue
        source = f"`{called}` returned" if called else "got"
        if op == "==":
            gaps.append(f"{source} {left}, the test expects {right}")
        else:
            gaps.append(f"{source} {left}, the test expects it {op} {right}")
    return list(dict.fromkeys(gaps))[:limit]


def _relative(root: Path, raw: str, files: set[str]) -> str | None:
    raw = raw.strip()
    try:
        candidate = (
            Path(raw).resolve().relative_to(root.resolve()).as_posix()
            if raw.startswith("/")
            else raw
        )
    except ValueError:
        candidate = raw
    candidate = candidate.removeprefix("./")
    if candidate in files:
        return candidate
    tails = [f for f in files if f.endswith("/" + candidate) or f.rsplit("/", 1)[-1] == candidate]
    return tails[0] if len(tails) == 1 else None


def _grep_word(root: Path, word: str) -> list[tuple[str, int, str]]:
    out = _git(root, "grep", "-n", "-w", "--untracked", "-I", "-e", word)
    hits = []
    for line in out.splitlines():
        path, _, rest = line.partition(":")
        number, _, text = rest.partition(":")
        if number.isdigit() and path.endswith(SOURCE_SUFFIXES):
            hits.append((path, int(number), text))
    return hits


MODIFIERS = (
    r"^\s*(?:export\s+(?:default\s+)?)?(?:pub(?:\([^)]*\))?\s+)?"
    r"(?:(?:public|private|protected|static|abstract|final|async|override|open|internal)\s+)*"
)
KEYWORDS = (
    r"(?:async\s+def|def|class|func|type|function|const|let|var|fn|struct|enum|trait"
    r"|interface|module)"
)


STATEMENTS = frozenset(
    ("if", "for", "while", "switch", "catch", "return", "function", "else", "do")
)


def defines(text: str, word: str) -> bool:
    name = re.escape(word)
    keyword_form = rf"{MODIFIERS}{KEYWORDS}\s+{name}\b"
    method_form = rf"^\s*func\s*\([^)]*\)\s*{name}\b"
    member_form = (
        rf"^\s*(?:(?:public|private|protected|static|async|override|readonly|get|set|"
        rf"final|abstract|synchronized)\s+)*(?:[\w<>\[\],.?]+\s+)?{name}\s*\([^)]*\)\s*"
        rf"(?::\s*[^{{=;]+)?\s*(?:throws\s+[\w.,\s]+)?\{{"
    )
    if word in STATEMENTS:
        return False
    pattern = rf"{keyword_form}|{method_form}|{member_form}|^\s*{name}\s*[:=]"
    return bool(re.search(pattern, text))


def file_of_test(root: Path, test_id: str, files: set[str]) -> str | None:
    """The file a failing test lives in, whether the runner names the file or only the test."""
    path = test_id.partition("::")[0]
    if path in files:
        return path
    name = test_id.split("::")[-1].split("/")[0].split("[")[0].strip()
    if not re.fullmatch(r"[A-Za-z_]\w*", name):
        return None
    for candidate, _, text in _grep_word(root, name):
        if is_test(candidate) and re.search(
            rf"\b(?:func|fn|def|function)\s+{re.escape(name)}\b", text
        ):
            return candidate
    return None


@dataclass(slots=True)
class Located:
    editable: list[str]
    spec: dict[str, str]
    reasons: dict[str, list[str]]
    new_names: list[str]


def _go_module(root: Path) -> str:
    mod = root / "go.mod"
    if not mod.exists():
        return ""
    found = re.search(r"(?m)^module\s+(\S+)", mod.read_text(errors="replace"))
    return found.group(1) if found else ""


def _imported_modules(root: Path, test_path: str, files: set[str]) -> list[str]:
    language = language_of(test_path)
    if language == "go":
        folder = test_path.rsplit("/", 1)[0] if "/" in test_path else ""
        found = [
            f
            for f in files
            if f.endswith(".go")
            and not is_test(f)
            and (f.rsplit("/", 1)[0] if "/" in f else "") == folder
            and f != test_path
        ]
        module = _go_module(root)
        text = (root / test_path).read_text(encoding="utf-8", errors="replace")
        for imported in re.findall(r'"([^"]+)"', text):
            if module and imported.startswith(module + "/"):
                package = imported[len(module) + 1 :]
                found += [
                    f
                    for f in files
                    if f.endswith(".go") and not is_test(f) and f.rsplit("/", 1)[0] == package
                ]
        return list(dict.fromkeys(found))
    if language in ("typescript", "tsx", "javascript"):
        text = (root / test_path).read_text(encoding="utf-8", errors="replace")
        base = Path(test_path).parent
        found = []
        for imported in re.findall(r"""from\s+['"](\.{1,2}/[^'"]+)['"]""", text):
            stem = (base / imported).as_posix()
            stem = str(Path(stem)).replace("\\", "/")
            for suffix in ("", ".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.js"):
                if f"{stem}{suffix}" in files:
                    found.append(f"{stem}{suffix}")
                    break
        return found
    if language != "python":
        return []
    try:
        tree = ast.parse((root / test_path).read_text(encoding="utf-8"))
    except (SyntaxError, OSError):
        return []
    found = []
    for node in ast.walk(tree):
        modules = []
        if isinstance(node, ast.ImportFrom) and node.module:
            modules = [node.module]
        elif isinstance(node, ast.Import):
            modules = [a.name for a in node.names]
        for module in modules:
            base = module.replace(".", "/")
            for candidate in (f"{base}.py", f"src/{base}.py", f"{base}/__init__.py"):
                if candidate in files:
                    found.append(candidate)
    return found


def _test_source(root: Path, test_id: str, path: str | None = None) -> str:
    path = path or test_id.partition("::")[0]
    name = test_id.split("::")[-1].split("/")[0].split("[")[0].strip()
    language = language_of(path)
    if language not in (None, "python"):
        try:
            text = (root / path).read_text(encoding="utf-8")
        except OSError:
            return ""
        for d in syntax_definitions(text, language):
            if d.name == name or d.name.endswith("." + name):
                return "\n".join(text.splitlines()[d.start - 1 : d.end])
        return ""
    try:
        text = (root / path).read_text(encoding="utf-8")
        tree = ast.parse(text)
    except (SyntaxError, OSError):
        return ""
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name:
            return "\n".join(
                text.splitlines()[node.lineno - 1 - len(node.decorator_list) : node.end_lineno]
            )
    return ""


def locate(root: Path, instruction: str, baseline: TestRun) -> Located:
    files = tracked_files(root)
    fileset = set(files)
    score: dict[str, float] = defaultdict(float)
    reasons: dict[str, list[str]] = defaultdict(list)

    def credit(path: str, points: float, why: str) -> None:
        score[path] += points
        if why not in reasons[path]:
            reasons[path].append(why)

    evidence = instruction + "\n" + (baseline.output if baseline.failing else "")
    for match in FRAME.finditer(evidence):
        raw, number = (
            (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
        )
        rel = _relative(root, raw, fileset)
        if rel and not is_test(rel):
            credit(rel, 6, f"in a traceback at line {number}")
    for match in PATH_WORD.finditer(instruction):
        rel = _relative(root, match.group(1), fileset)
        if rel:
            credit(rel, 5, "named in the task")
    new_names = []
    named = " ".join(m.group(1) for m in PATH_WORD.finditer(instruction))
    for word in identifiers(instruction):
        if word in named:
            continue
        hits = _grep_word(root, word)
        if not hits:
            if written_as_code(instruction, word) and not mentioned_anywhere(root, word):
                new_names.append(word)
            continue
        defined = {p for p, _, text in hits if defines(text, word)}
        for path in defined:
            credit(path, 4, f"defines {word}")
        for path in {p for p, _, _ in hits} - defined:
            if not is_test(path):
                credit(path, 1, f"uses {word}")
    words = terms(instruction)
    for first, second in itertools.pairwise(words):
        for path in _grep_files(root, f"{first}_{second}"):
            if not is_test(path):
                credit(path, 3, f"mentions {first}_{second}")
    for word in words:
        found = [p for p in _grep_files(root, word) if not is_test(p)]
        for path in found:
            credit(path, min(2.0, 2.0 / len(found)), f"mentions {word}")
        for path in files:
            stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
            if not is_test(path) and stem in (word, f"{word}s", word.removesuffix("s")):
                credit(path, 4, f"named {stem}")
    spec: dict[str, str] = {}
    for test_id in baseline.failing[:6]:
        test_path = file_of_test(root, test_id, fileset) or ""
        source = _test_source(root, test_id, test_path) if test_path else ""
        if source:
            spec[test_id] = source
        if test_path in fileset:
            for module in _imported_modules(root, test_path, fileset):
                if not is_test(module):
                    credit(module, 2, f"imported by failing {test_path}")
            for word in set(re.findall(r"\b([A-Za-z_]\w{2,})\(", source)) - KNOWN:
                for path, _, text in _grep_word(root, word):
                    if not is_test(path) and defines(text, word):
                        credit(path, 3, f"defines {word}, called by the failing test")
    for test_path in {p for p in score if is_test(p)}:
        score.pop(test_path, None)
    leaders = sorted(score, key=lambda p: (-score[p], p))[:2]
    for leader in leaders:
        if language_of(leader) in ("python", "go", "typescript", "tsx", "javascript"):
            for module in _imported_modules(root, leader, fileset):
                if not is_test(module) and module != leader:
                    credit(module, 0.5, f"imported by {leader}")
    ranked = sorted(score, key=lambda p: (-score[p], p))
    floor = score[ranked[0]] * 0.25 if ranked else 0
    chosen, lines = [], 0
    for path in [p for p in ranked if score[p] >= floor]:
        size = len((root / path).read_text(encoding="utf-8", errors="replace").splitlines())
        if chosen and (
            len(chosen) >= MAX_FILES or lines + min(size, WHOLE_FILE_LINES) > LINE_BUDGET
        ):
            break
        chosen.append(path)
        lines += min(size, WHOLE_FILE_LINES)
    return Located(chosen, spec, {p: reasons[p] for p in chosen}, new_names)


def written_as_code(text: str, word: str) -> bool:
    """A name the task introduces is spelled like code: snake case, backticks, or a call."""
    escaped = re.escape(word)
    return "_" in word.strip("_") or bool(re.search(rf"`{escaped}`|\b{escaped}\s*\(", text))


PATHS = re.compile(r"(?<![\w.])/[\w{}/.:<>-]+|\{[\w.]+\}")
QUOTED = re.compile(r"(?<![A-Za-z])'[^'\n]*'(?![A-Za-z])|\"[^\"\n]*\"")


def identifiers(text: str) -> list[str]:
    """Names in the task, leaving out quoted values like 'Hello_World'."""
    found = []
    for match in IDENT.finditer(PATHS.sub(" ", QUOTED.sub(" ", text))):
        word = next(g for g in match.groups() if g)
        shouted = word.isupper() and "_" not in word and len(word) < 5
        if len(word) >= 3 and word not in KNOWN and not shouted:
            found.append(word)
    return list(dict.fromkeys(found))


def terms(text: str) -> list[str]:
    words = []
    for word in re.findall(r"[a-z]{3,}", text.lower()):
        if word in STOP:
            continue
        if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        words.append(word)
    return list(dict.fromkeys(words))


def _grep_files(root: Path, term: str) -> list[str]:
    out = _git(root, "grep", "-l", "-i", "-F", "--untracked", "-I", "-e", term)
    return [p for p in out.splitlines() if p.endswith(SOURCE_SUFFIXES)]


def rename_pattern(old: str) -> str:
    """Where a rename applies: the name, and names built from it in the codebase's own style."""
    escaped = re.escape(old)
    if "_" in old.strip("_"):
        return rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])"
    if old[:1].isupper() and any(c.isupper() for c in old[1:]):
        return rf"(?<![A-Z]){escaped}(?![a-z0-9])"
    if any(c.isupper() for c in old[1:]):
        return rf"(?<![A-Za-z0-9]){escaped}(?![a-z0-9])"
    return rf"\b{escaped}\b"


def rename_everywhere(root: Path, old: str, new: str) -> list[str]:
    pattern = rename_pattern(old)
    changed = []
    for path in sorted(_grep_files(root, old)):
        target = root / path
        text = target.read_text(encoding="utf-8")
        updated = re.sub(pattern, new, text)
        if updated != text:
            target.write_text(updated, encoding="utf-8")
            changed.append(path)
    return changed


def _drop_lines(text: str, start: int, end: int) -> str:
    lines = text.splitlines(keepends=True)
    kept = lines[: start - 1] + lines[end:]
    joined = "".join(kept)
    joined = re.sub(r"\n{4,}", "\n\n\n", joined)
    return joined.rstrip("\n") + "\n" if joined.strip() else ""


def _definition_span(tree: ast.AST, name: str) -> tuple[int, int] | None:
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and node.name == name
        ):
            first = min([node.lineno] + [d.lineno for d in node.decorator_list])
            return first, node.end_lineno or node.lineno
    return None


def _without_import(text: str, name: str) -> str:
    def fix(match: re.Match[str]) -> str:
        names = [n.strip() for n in match.group(2).split(",") if n.strip() and n.strip() != name]
        return f"{match.group(1)}{', '.join(names)}\n" if names else ""

    return re.sub(
        rf"^(from\s+[\w.]+\s+import\s+)([^\n(]*\b{re.escape(name)}\b[^\n]*)\n",
        fix,
        text,
        flags=re.M,
    )


COMMENT_LINE = re.compile(r"^\s*(?://|#|/\*|\*|--)")


def _with_comments(lines: list[str], start: int) -> int:
    while start > 1 and COMMENT_LINE.match(lines[start - 2]) and lines[start - 2].strip():
        start -= 1
    return start


def _spans_named(text: str, path: str, name: str) -> list[tuple[int, int]]:
    language = language_of(path)
    if language == "python":
        span = _definition_span(ast.parse(text), name)
        return [span] if span else []
    lines = text.splitlines()
    return [
        (_with_comments(lines, d.start), d.end)
        for d in syntax_definitions(text, language or "")
        if d.name == name or d.name.endswith("." + name)
    ][:1]


def _test_spans_using(text: str, path: str, name: str) -> list[tuple[int, int]]:
    language = language_of(path)
    word = re.compile(rf"\b{re.escape(name)}\b")
    if language == "python":
        tree = ast.parse(text)
        return [
            (min([n.lineno] + [d.lineno for d in n.decorator_list]), n.end_lineno or n.lineno)
            for n in tree.body
            if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
            and word.search(ast.get_source_segment(text, n) or "")
        ]
    lines = text.splitlines()
    spans = [
        (_with_comments(lines, d.start), d.end)
        for d in syntax_definitions(text, language or "")
        if d.kind == "function" and word.search("\n".join(lines[d.start - 1 : d.end]))
    ]
    if language in ("typescript", "tsx", "javascript"):
        for node in syntax_parse(text, language).root_node.named_children:
            call = node.named_children[0] if node.type == "expression_statement" else None
            callee = call.child_by_field_name("function") if call is not None else None
            named = callee is not None and callee.text.decode() in ("test", "it", "describe")
            if named and word.search(node.text.decode()):
                start = _with_comments(lines, node.start_point[0] + 1)
                spans.append((start, node.end_point[0] + 1))
    return _outermost(spans)


def _without_named_import(text: str, name: str) -> str:
    def fix(match: re.Match[str]) -> str:
        names = [n.strip() for n in match.group(2).split(",") if n.strip() and n.strip() != name]
        return f"{match.group(1)}{{ {', '.join(names)} }}{match.group(3)}" if names else ""

    word = re.escape(name)
    pattern = rf"^(import\s+)\{{([^}}]*\b{word}\b[^}}]*)\}}(\s+from\s+['\"][^'\"]+['\"];?\n)"
    return re.sub(pattern, fix, text, flags=re.M)


def remove_definition(root: Path, name: str, with_tests: bool) -> tuple[list[str], str]:
    changed: list[str] = []
    for path in sorted({p for p, _, text in _grep_word(root, name) if defines(text, name)}):
        if language_of(path) is None or is_test(path):
            continue
        text = (root / path).read_text(encoding="utf-8")
        spans = _spans_named(text, path, name)
        if spans:
            (root / path).write_text(_drop_lines(text, *spans[0]), encoding="utf-8")
            changed.append(path)
    if not changed:
        return [], f"nothing defines {name} as a function, method or type"
    for path in sorted({p for p, _, _ in _grep_word(root, name)}):
        if not is_test(path) or language_of(path) is None or not with_tests:
            continue
        text = (root / path).read_text(encoding="utf-8")
        for span_start, span_end in sorted(_test_spans_using(text, path, name), reverse=True):
            text = _drop_lines(text, span_start, span_end)
        if path.endswith(".py"):
            text = _without_import(text, name)
        elif language_of(path) in ("typescript", "tsx", "javascript"):
            text = _without_named_import(text, name)
        (root / path).write_text(text, encoding="utf-8")
        changed.append(path)
    remaining = sorted({p for p, _, _ in _grep_word(root, name)})
    if remaining:
        return changed, f"{name} is still used in {', '.join(remaining)}"
    return changed, ""


def _show(root: Path, path: str) -> str:
    target = root / path
    if not target.exists():
        return f"--- {path} (does not exist yet)\n"
    text = target.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    if len(lines) > WHOLE_FILE_LINES:
        text = (
            "\n".join(lines[:WHOLE_FILE_LINES])
            + f"\n... ({len(lines) - WHOLE_FILE_LINES} more lines)"
        )
    return f"--- {path}\n{text}\n"


def _prompt(
    root: Path,
    instruction: str,
    located: Located,
    editable: list[str],
    run: TestRun,
    feedback: list[str],
    round_number: int,
    context: str = "",
) -> str:
    parts = [f"Task:\n{instruction.strip()}\n"]
    if context:
        parts.append(
            f"Context, for understanding only; do just the task above:\n{context.strip()}\n"
        )
    if run.failing:
        label = "Tests failing before any change" if round_number == 1 else "Tests failing now"
        parts.append(f"{label}: {', '.join(run.failing[:8])}\n{failure_excerpt(run.output)}\n")
        gaps = expectation_gaps(run.output)
        if gaps:
            parts.append("What the assertions show:\n" + "\n".join(f"- {g}" for g in gaps) + "\n")
    elif run.passed:
        parts.append("All tests pass now.\n")
    if located.spec:
        parts.append(
            "Failing tests (the specification, do not edit):\n"
            + "\n\n".join(f"# {k}\n{v}" for k, v in located.spec.items())
            + "\n"
        )
    if located.new_names:
        parts.append(
            "Names the task introduces, not defined anywhere yet: "
            + ", ".join(located.new_names)
            + "\n"
        )
    if feedback:
        parts.append(
            "Problems with the last attempt:\n" + "\n".join(f"- {f}" for f in feedback) + "\n"
        )
    parts.append("Files you may edit:\n" + "\n".join(_show(root, p) for p in editable))
    return "\n".join(parts)


def clean_path(root: Path, raw: str) -> str:
    path = raw.strip().strip("`'\"")
    prefix = str(root.resolve()) + "/"
    if path.startswith(prefix):
        path = path[len(prefix) :]
    return path.removeprefix("./").lstrip("/")


def symbols_of(root: Path, path: str) -> list[tuple[str, int, int]]:
    language = language_of(path)
    if language is None:
        return []
    if language != "python":
        try:
            text = (root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return []
        return [(d.name, d.start, d.end) for d in syntax_definitions(text, language)]
    try:
        tree = ast.parse((root / path).read_text(encoding="utf-8"))
    except (SyntaxError, OSError, UnicodeDecodeError):
        return []
    found: list[tuple[str, int, int]] = []
    imports = [n for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]
    if imports:
        found.append(("<imports>", imports[0].lineno, imports[-1].end_lineno or imports[-1].lineno))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            start = min([node.lineno] + [d.lineno for d in node.decorator_list])
            found.append((node.name, start, node.end_lineno or node.lineno))
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                        first = min([item.lineno] + [d.lineno for d in item.decorator_list])
                        found.append(
                            (f"{node.name}.{item.name}", first, item.end_lineno or item.lineno)
                        )
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [n.id for n in targets if isinstance(n, ast.Name)]
            if names:
                found.append((names[0], node.lineno, node.end_lineno or node.lineno))
    return found


def symbol_targets(root: Path, editable: list[str]) -> list[str]:
    targets = []
    for path in editable:
        if language_of(path) and (root / path).exists():
            targets += [f"{path}::{name}" for name, _, _ in symbols_of(root, path)]
            targets.append(f"{path}::<end>")
    return targets


def apply_symbol_changes(root: Path, changes: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    by_file: dict[str, list[tuple[str, str]]] = defaultdict(list)
    problems: list[str] = []
    for change in changes:
        path, _, name = str(change.get("target", "")).partition("::")
        code = str(change.get("code", "")).strip("\n")
        if not code.strip():
            problems.append(f"{path}::{name} was given no code")
            continue
        by_file[path].append((name, code))
    changed = []
    for path, items in by_file.items():
        target = root / path
        if not target.exists():
            problems.append(f"{path} does not exist")
            continue
        lines = target.read_text(encoding="utf-8").splitlines()
        spans = {name: (start, end) for name, start, end in symbols_of(root, path)}
        tail: list[str] = []
        placed = []
        for name, code in items:
            if name == "<end>":
                tail.append(code)
            elif name in spans:
                placed.append((spans[name], code))
            else:
                problems.append(f"{path} has no {name}")
        for (start, end), code in sorted(placed, key=lambda item: -item[0][0]):
            actual = "\n".join(lines[start - 1 : end])
            lines[start - 1 : end] = reindent(actual, code).splitlines()
        text = "\n".join(lines).rstrip("\n") + "\n"
        for code in tail:
            body = text.rstrip("\n")
            text = (
                (body + "\n\n\n" if body.strip() else body + ("\n" if body else ""))
                + code.rstrip("\n")
                + "\n"
            )
        if text != target.read_text(encoding="utf-8"):
            target.write_text(text, encoding="utf-8")
            changed.append(path)
    return changed, problems


def apply_model_edits(
    root: Path, edits: list[dict[str, Any]], editable: list[str], protected: set[str]
) -> tuple[list[str], list[str]]:
    changed: list[str] = []
    problems: list[str] = []
    for edit in edits:
        path = clean_path(root, str(edit.get("path", "")))
        find, replace = str(edit.get("find", "")), str(edit.get("replace", ""))
        target = (root / path).resolve()
        if not path or root.resolve() not in target.parents:
            problems.append(f"{path!r} is outside the repository")
            continue
        if path in protected:
            problems.append(f"{path} is a failing test the task points at; change the code instead")
            continue
        if not target.exists():
            if find.strip() or path in editable or not replace.strip():
                problems.append(f"{path} does not exist; to create it give an empty find")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                replace if replace.endswith("\n") else replace + "\n", encoding="utf-8"
            )
            changed.append(path)
            continue
        if path not in editable:
            problems.append(f"{path} is not one of the files you may edit")
            continue
        text = target.read_text(encoding="utf-8")
        if not find.strip():
            problems.append(f"{path} exists; an empty find only creates new files")
            continue
        span = find_span(text, find)
        if span is None:
            count = text.count(find)
            problems.append(
                f"in {path}, find matched {count} times; copy it exactly from the file "
                "and include enough lines to be unique"
            )
            continue
        actual, how = span
        new = reindent(actual, replace) if how == "indentation ignored" else replace
        if actual.endswith("\n") and not new.endswith("\n"):
            new += "\n"
        target.write_text(text.replace(actual, new, 1), encoding="utf-8")
        if path not in changed:
            changed.append(path)
    return changed, problems


def syntax_errors(root: Path, paths: list[str]) -> list[str]:
    errors = []
    for path in paths:
        language = language_of(path)
        if language is None or not (root / path).exists():
            continue
        if language != "python":
            text = (root / path).read_text(encoding="utf-8", errors="replace")
            errors += [f"{path} {problem}" for problem in syntax_problems(text, language)]
            continue
        try:
            ast.parse((root / path).read_text(encoding="utf-8"), filename=path)
        except SyntaxError as exc:
            errors.append(f"{path} line {exc.lineno}: {exc.msg}")
    return errors


def _snapshot(root: Path, paths: list[str]) -> dict[str, str | None]:
    return {
        p: (root / p).read_text(encoding="utf-8") if (root / p).exists() else None for p in paths
    }


def _restore(root: Path, snapshot: dict[str, str | None]) -> None:
    for path, text in snapshot.items():
        if text is None:
            (root / path).unlink(missing_ok=True)
        else:
            (root / path).write_text(text, encoding="utf-8")


@dataclass(slots=True)
class Candidate:
    score: int
    state: dict[str, str | None]
    run: TestRun
    problems: list[str]
    missing: list[str]
    changed: list[str]
    size: int = 0

    @property
    def rank(self) -> tuple[int, int]:
        return self.score, self.size


def diff_size(root: Path) -> int:
    changed_paths(root)
    total = 0
    for line in _git(root, "diff", "--numstat", "HEAD").splitlines():
        added, removed, _ = [*line.split("\t"), "", ""][:3]
        total += int(added) if added.isdigit() else 0
        total += int(removed) if removed.isdigit() else 0
    return total


FAIL_AT = re.compile(r"^(\S+\.py):(\d+): (?:AssertionError|assert)", re.M)


def stale_assertions(root: Path, output: str) -> list[tuple[str, int, str, str]]:
    found = []
    for block in re.split(r"\n_{3,} .+ _{3,}\n", output):
        where = FAIL_AT.search(block)
        if not where or not is_test(where.group(1)) or not (root / where.group(1)).exists():
            continue
        path, number = where.group(1), int(where.group(2))
        source = (root / path).read_text(encoding="utf-8").splitlines()
        if not 0 < number <= len(source):
            continue
        line = source[number - 1]
        for match in map(ASSERTION.match, block.splitlines()):
            if not match:
                continue
            left, op, right = _literal(match.group(1)), match.group(2), _literal(match.group(3))
            if op == "in" and isinstance(left, str) and isinstance(right, str):
                close = difflib.get_close_matches(left.strip(), right.splitlines(), 1, 0.6)
                old, new = left, close[0].strip() if close else None
            elif op == "==" and match.group(3) in line:
                old, new = right, left
            else:
                continue
            if new is None or old == new:
                continue
            for quote in ('"', "'"):
                literal = f"{quote}{old}{quote}" if isinstance(old, str) else repr(old)
                if literal in line:
                    replacement = f"{quote}{new}{quote}" if isinstance(new, str) else repr(new)
                    found.append((path, number, literal, replacement))
                    break
    return found


def apply_stale_assertions(root: Path, updates: list[tuple[str, int, str, str]]) -> list[str]:
    changed = []
    for path, number, old, new in updates:
        lines = (root / path).read_text(encoding="utf-8").split("\n")
        lines[number - 1] = lines[number - 1].replace(old, new, 1)
        (root / path).write_text("\n".join(lines), encoding="utf-8")
        changed.append(f"{path}:{number} {old} -> {new}")
    return changed


def _in_head(root: Path, path: str) -> bool:
    return (
        subprocess.run(
            ["git", "-C", str(root), "cat-file", "-e", f"HEAD:{path}"],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )


def working_state(root: Path) -> dict[str, str | None]:
    return _snapshot(root, changed_paths(root))


def set_state(root: Path, state: dict[str, str | None]) -> None:
    for path in changed_paths(root):
        if path in state:
            continue
        if _in_head(root, path):
            _git(root, "checkout", "HEAD", "--", path)
        else:
            (root / path).unlink(missing_ok=True)
            _git(root, "rm", "--cached", "-q", "--ignore-unmatch", path)
    _restore(root, state)


def _head_text(root: Path, path: str) -> str | None:
    if not _in_head(root, path):
        return None
    return subprocess.run(
        ["git", "-C", str(root), "show", f"HEAD:{path}"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout


def _node_key(node: ast.stmt) -> str | None:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return node.name
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    return None


def _span(node: ast.stmt) -> tuple[int, int]:
    decorators = getattr(node, "decorator_list", [])
    return min([node.lineno] + [d.lineno for d in decorators]), node.end_lineno or node.lineno


def _outermost(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    kept: list[tuple[int, int]] = []
    for start, end in sorted(spans, key=lambda s: (s[0], -s[1])):
        if not kept or start > kept[-1][1]:
            kept.append((start, end))
    return kept


def _keep_unchanged_any(original: str, updated: str, language: str) -> str:
    def whole(text: str) -> str:
        return fingerprint(syntax_parse(text, language).root_node)

    after = whole(updated)
    if whole(original) == after:
        return original
    old = {d.name: d for d in syntax_definitions(original, language)}
    old_lines, new_lines = original.splitlines(), updated.splitlines()
    same = {
        (d.start, d.end): old[d.name]
        for d in syntax_definitions(updated, language)
        if d.name in old and old[d.name].fingerprint == d.fingerprint
    }
    for start, end in sorted(_outermost(list(same)), reverse=True):
        source = same[(start, end)]
        new_lines[start - 1 : end] = old_lines[source.start - 1 : source.end]
    merged = "\n".join(new_lines) + ("\n" if updated.endswith("\n") else "")
    return merged if whole(merged) == after else updated


def keep_unchanged_definitions(original: str, updated: str, language: str = "python") -> str:
    if language != "python":
        return _keep_unchanged_any(original, updated, language)
    try:
        before, after = ast.parse(original), ast.parse(updated)
    except SyntaxError:
        return updated
    if ast.dump(before) == ast.dump(after):
        return original
    old_lines, new_lines = original.splitlines(), updated.splitlines()
    replacements = []

    def pair(old_body: list[ast.stmt], new_body: list[ast.stmt]) -> None:
        old_by_key = {k: n for n in old_body if (k := _node_key(n))}
        for node in new_body:
            key = _node_key(node)
            old = old_by_key.get(key) if key else None
            if old is None:
                continue
            if ast.dump(old) == ast.dump(node):
                start, end = _span(old)
                replacements.append((_span(node), old_lines[start - 1 : end]))
            elif isinstance(node, ast.ClassDef) and isinstance(old, ast.ClassDef):
                pair(old.body, node.body)

    pair(before.body, after.body)
    for (start, end), text in sorted(replacements, key=lambda r: -r[0][0]):
        new_lines[start - 1 : end] = text
    merged = "\n".join(new_lines) + ("\n" if updated.endswith("\n") else "")
    try:
        return merged if ast.dump(ast.parse(merged)) == ast.dump(after) else updated
    except SyntaxError:
        return updated


def drop_noise(root: Path, changed: list[str], start: dict[str, str | None]) -> list[str]:
    kept = []
    for path in changed:
        target = root / path
        original = start[path] if path in start else _head_text(root, path)
        language = language_of(path)
        if original is None or language is None or not target.exists():
            kept.append(path)
            continue
        merged = keep_unchanged_definitions(original, target.read_text(encoding="utf-8"), language)
        target.write_text(merged, encoding="utf-8")
        if merged != original:
            kept.append(path)
    return kept


def mentioned_anywhere(root: Path, word: str) -> bool:
    """Whether the repository mentions the word in any file at all, schema and config included."""
    out = _git(root, "grep", "-l", "-w", "-F", "--untracked", "-I", "-e", word)
    return bool(out.strip())


def _function_or_type(root: Path, path: str, word: str) -> bool:
    language = language_of(path)
    if language is None or not (root / path).exists():
        return False
    text = (root / path).read_text(encoding="utf-8", errors="replace")
    return any(
        (d.name == word or d.name.endswith("." + word)) and d.kind in ("function", "type")
        for d in syntax_definitions(text, language)
    )


def named_definitions(root: Path, instruction: str) -> list[tuple[str, str]]:
    """The functions and types the task names: the ones a correct change is expected to touch."""
    names = set(identifiers(instruction))
    found = []
    for word in sorted(names):
        for path, _, text in _grep_word(root, word):
            if (
                language_of(path)
                and not is_test(path)
                and defines(text, word)
                and _function_or_type(root, path, word)
            ):
                found.append((path, word))
    return list(dict.fromkeys(found))


def _segment(text: str | None, name: str, language: str = "python") -> str | None:
    if text is None:
        return None
    if language != "python":
        return next(
            (
                d.fingerprint
                for d in syntax_definitions(text, language)
                if d.name == name or d.name.endswith("." + name)
            ),
            None,
        )
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt) and _node_key(node) == name:
            return ast.dump(node)
    return None


def untouched(root: Path, named: list[tuple[str, str]]) -> list[str]:
    left = []
    for path, name in named:
        now = (root / path).read_text(encoding="utf-8") if (root / path).exists() else None
        language = language_of(path) or "python"
        current = _segment(now, name, language)
        if current is not None and current == _segment(_head_text(root, path), name, language):
            left.append(name)
    return left


EXAMPLE = re.compile(
    r"`?([A-Za-z_]\w*)\(([^()]*)\)`?\s+(?:returns|gives|is)\s+(\S+?)[,;.]?\s+"
    r"(?:but|while|when)\s+(?:it\s+)?should\s+(?:be|return|give)\s+([^\s,;]+?)[.,;]?(?:\s|$)",
    re.I,
)


def example_test(root: Path, instruction: str) -> Path | None:
    cases = []
    for match in EXAMPLE.finditer(instruction):
        name, args, expected = match.group(1), match.group(2), match.group(4)
        try:
            ast.parse(f"{name}({args}) == {expected}", mode="eval")
        except SyntaxError:
            continue
        module = next(
            (
                p
                for p, _, text in _grep_word(root, name)
                if p.endswith(".py") and not is_test(p) and defines(text, name)
            ),
            None,
        )
        if module is None:
            continue
        dotted = module.removesuffix(".py").removeprefix("src/").replace("/", ".")
        cases.append(
            f"from {dotted} import {name}\n\n\n"
            f"def test_example_{len(cases)}():\n    assert {name}({args}) == {expected}\n"
        )
    if not cases:
        return None
    folder = home_for(root) / "examples"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "test_task_examples.py"
    target.write_text("\n\n".join(cases), encoding="utf-8")
    return target


def undefined_names(source: str, filename: str = "<module>") -> set[str]:
    try:
        table = symtable.symtable(source, filename, "exec")
    except SyntaxError:
        return set()
    assigned = {s.get_name() for s in table.get_symbols() if s.is_assigned() or s.is_imported()}
    missing: set[str] = set()

    def walk(scope: symtable.SymbolTable) -> None:
        for symbol in scope.get_symbols():
            name = symbol.get_name()
            module_level = scope is table
            if not symbol.is_referenced() or not (symbol.is_global() or module_level):
                continue
            if name in assigned or name in KNOWN or symbol.is_parameter():
                continue
            missing.add(name)
        for child in scope.get_children():
            walk(child)

    walk(table)
    return missing


def _drop_duplicates_any(root: Path, path: str, text: str, language: str) -> list[str]:
    seen: dict[str, str] = {}
    drop: list[tuple[int, int]] = []
    problems = []
    for d in syntax_definitions(text, language):
        if d.name in seen and seen[d.name] == d.fingerprint:
            drop.append((d.start, d.end))
        elif d.name in seen:
            problems.append(f"{path} defines {d.name} twice, differently; keep one")
        seen[d.name] = d.fingerprint
    if drop:
        lines = text.splitlines()
        for start, end in sorted(_outermost(drop), reverse=True):
            del lines[start - 1 : end]
        cleaned = re.sub(r"\n{4,}", "\n\n\n", "\n".join(lines)).rstrip("\n") + "\n"
        (root / path).write_text(cleaned, encoding="utf-8")
    return problems


def drop_duplicates(root: Path, changed: list[str]) -> list[str]:
    """Remove a top-level definition or import repeated word for word; report ones that differ."""
    problems = []
    for path in changed:
        language = language_of(path)
        if language is None or not (root / path).exists():
            continue
        text = (root / path).read_text(encoding="utf-8")
        if language != "python":
            problems += _drop_duplicates_any(root, path, text, language)
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        seen: dict[str, str] = {}
        drop: list[tuple[int, int]] = []
        for node in tree.body:
            key = _node_key(node) or (
                ast.dump(node) if isinstance(node, ast.Import | ast.ImportFrom) else None
            )
            if key is None:
                continue
            dump = ast.dump(node)
            if key in seen and seen[key] == dump:
                drop.append(_span(node))
            elif key in seen:
                problems.append(f"{path} defines {key} twice, differently; keep one")
            seen[key] = dump
        if drop:
            lines = text.splitlines()
            for start, end in sorted(drop, reverse=True):
                del lines[start - 1 : end]
            cleaned = re.sub(r"\n{4,}", "\n\n\n", "\n".join(lines)).rstrip("\n") + "\n"
            (root / path).write_text(cleaned, encoding="utf-8")
    return problems


GOPLS = shutil.which("gopls") or str(Path.home() / "go" / "bin" / "gopls")


def _gofmt_clean(text: str) -> bool:
    if not shutil.which("gofmt"):
        return False
    out = subprocess.run(["gofmt", "-l"], input=text, capture_output=True, text=True, check=False)
    return out.returncode == 0 and not out.stdout.strip()


def tidy_go(root: Path, changed: list[str], start: dict[str, str | None]) -> None:
    """Imports fixed by gopls and layout by gofmt, the way every Go repository expects."""
    for path in changed:
        if not path.endswith(".go") or not (root / path).exists():
            continue
        if Path(GOPLS).exists():
            subprocess.run(
                [GOPLS, "imports", "-w", path],
                cwd=str(root),
                capture_output=True,
                timeout=60,
                check=False,
                env=scrubbed_env(root),
            )
        original = start[path] if path in start else _head_text(root, path)
        if original is None or _gofmt_clean(original):
            subprocess.run(
                ["gofmt", "-w", path], cwd=str(root), capture_output=True, timeout=30, check=False
            )


JS_LANGUAGES = ("typescript", "tsx", "javascript")


def _js_declared_and_called(text: str, language: str) -> tuple[set[str], set[str]]:
    tree = syntax_parse(text, language)
    declared: set[str] = set()
    called: set[str] = set()
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type in ("import_specifier", "namespace_import", "import_clause"):
            declared |= {c.text.decode() for c in node.named_children if c.type == "identifier"}
        name = node.child_by_field_name("name")
        if name is not None and node.type in (
            "function_declaration",
            "class_declaration",
            "variable_declarator",
            "method_definition",
            "interface_declaration",
            "type_alias_declaration",
            "required_parameter",
            "optional_parameter",
        ):
            declared.add(name.text.decode())
        if (
            node.type == "identifier"
            and node.parent is not None
            and node.parent.type in ("formal_parameters", "required_parameter", "arrow_function")
        ):
            declared.add(node.text.decode())
        if node.type in ("call_expression", "new_expression"):
            callee = node.child_by_field_name("function") or node.child_by_field_name("constructor")
            if callee is not None and callee.type == "identifier":
                called.add(callee.text.decode())
        stack.extend(node.children)
    return declared, called


def _js_import_line(root: Path, path: str, name: str) -> str | None:
    pattern = (
        rf"export[[:space:]]+(default[[:space:]]+)?(async[[:space:]]+)?"
        rf"(function|class|const|let|interface|type)[[:space:]]+{name}([^A-Za-z0-9_]|$)"
    )
    out = _git(root, "grep", "-l", "-E", "--untracked", "-e", pattern)
    homes = [
        h
        for h in out.splitlines()
        if h != path and language_of(h) in JS_LANGUAGES and not is_test(h)
    ]
    if len(homes) != 1:
        return None
    relative = os.path.relpath(Path(homes[0]), Path(path).parent).replace(os.sep, "/")
    relative = relative if relative.startswith(".") else f"./{relative}"
    imports = _git(root, "grep", "-h", "-F", "--untracked", "-e", "from ").splitlines()
    keeps_suffix = any(
        re.search(r"""from\s+['"]\.{1,2}/[^'"]+\.(?:ts|js)['"]""", line) for line in imports
    )
    if not keeps_suffix:
        relative = re.sub(r"\.(tsx?|jsx?|mjs)$", "", relative)
    return f'import {{ {name} }} from "{relative}";'


def _add_js_imports(root: Path, path: str) -> list[str]:
    language = language_of(path) or ""
    text = (root / path).read_text(encoding="utf-8")
    declared, called = _js_declared_and_called(text, language)
    lines = [
        line for name in sorted(called - declared) if (line := _js_import_line(root, path, name))
    ]
    if not lines:
        return []
    existing = text.splitlines()
    last = max((i for i, line in enumerate(existing) if line.startswith("import ")), default=-1)
    gap = [] if last >= 0 else [""]
    existing[last + 1 : last + 1] = lines + gap
    (root / path).write_text(
        "\n".join(existing) + ("\n" if text.endswith("\n") else ""), encoding="utf-8"
    )
    return [f"{path}: {line}" for line in lines]


def add_missing_imports(root: Path, changed: list[str]) -> list[str]:
    added = []
    for path in changed:
        if language_of(path) in JS_LANGUAGES and (root / path).exists():
            added += _add_js_imports(root, path)
            continue
        if not path.endswith(".py") or not (root / path).exists():
            continue
        text = (root / path).read_text(encoding="utf-8")
        lines = text.splitlines()
        new_imports = []
        for name in sorted(undefined_names(text, path)):
            homes = sorted(
                {
                    p
                    for p, _, line in _grep_word(root, name)
                    if p.endswith(".py")
                    and p != path
                    and not is_test(p)
                    and defines(line, name)
                    and not line.startswith((" ", "\t"))
                }
            )
            if len(homes) != 1:
                continue
            module = homes[0].removesuffix(".py").removeprefix("src/").replace("/", ".")
            new_imports.append(f"from {module} import {name}")
        if not new_imports:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        imports = [n for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]
        at = (imports[-1].end_lineno or 0) if imports else 0
        lines[at:at] = new_imports + ([] if imports else [""])
        (root / path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        added += [f"{path}: {line}" for line in new_imports]
    return added


def changed_paths(root: Path) -> list[str]:
    _git(root, "add", "-N", ".")
    return [p for p in _git(root, "diff", "--name-only").splitlines() if p]


def defined_in_tree(root: Path, name: str) -> bool:
    """Whether any source file defines the name, by its syntax tree, falling back to the pattern."""
    hits = _grep_word(root, name)
    if any(defines(text, name) for _, _, text in hits):
        return True
    for path in dict.fromkeys(p for p, _, _ in hits):
        language = language_of(path)
        if language is None or not (root / path).exists():
            continue
        text = (root / path).read_text(encoding="utf-8", errors="replace")
        if any(
            d.name == name or d.name.endswith("." + name)
            for d in syntax_definitions(text, language)
        ):
            return True
    return False


def _undefined(root: Path, names: list[str]) -> list[str]:
    return [n for n in names if not defined_in_tree(root, n)]


def with_extra_test(command: str, path: Path) -> str:
    """The command with one more test file, still collecting the project's own tests."""
    words = command.split()
    after = words[words.index(next(w for w in words if "pytest" in w)) + 1 :]
    positional = [w for w in after if not w.startswith("-") and w not in ("no:cacheprovider",)]
    return f"{command}{'' if positional else ' .'} {path}"


PROBE_SCHEMA = {
    "type": "object",
    "properties": {"test": {"type": "string"}},
    "required": ["test"],
    "additionalProperties": False,
}

PROBE_SYSTEM = """You write one pytest test that passes only when the task is done.

Name it test_task. Import what it needs from the project with absolute
imports. Do not use fixtures. Build any objects it needs inline. Assert the
behaviour the task asks for, using the values the task gives. Reply with
JSON: {"test": "<the complete test module>"}."""


async def probe_test(
    router: Any, root: Path, instruction: str, located: Located, python: str, doubt: str = ""
) -> bool | None:
    """Whether a test written for the task passes on the untouched code, None if unknown."""
    prompt = f"Task:\n{instruction}\n\nCode:\n" + "\n".join(
        _show(root, p) for p in located.editable
    )
    crashed, used = "", []
    for _ in range(PROBE_ATTEMPTS):
        try:
            note = doubt + _crash_note(crashed, root, located.editable, used)
            replies = await _ask(router, PROBE_SYSTEM, prompt + note, PROBE_SCHEMA, "test", 0.0)
        except (ModelError, ValueError):
            return None
        source = replies[0] if replies else ""
        source = source if isinstance(source, str) else ""
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return None
        tests = [
            n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("test")
        ]
        given = _given_values(instruction)
        if given and not any(value in source for value in given):
            return None
        defined = {name for p in located.editable for name, _, _ in symbols_of(root, p)}
        used = {
            getattr(n, "id", None) or getattr(n, "attr", None)
            for n in ast.walk(tree)
            if isinstance(n, ast.Name | ast.Attribute)
        } | {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        if not tests or not used & defined:
            return None
        folder = home_for(root) / "probe"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "test_probe.py"
        target.write_text(source, encoding="utf-8")
        run = await asyncio.to_thread(
            run_suite, root, f"python -m pytest -q -p no:cacheprovider {target}", python
        )
        if run.passed:
            return True
        if run.failing and ("AssertionError" in run.output or "DID NOT RAISE" in run.output):
            return False
        crashed, used = run.output, _python_imports(root, source)
    return None


PROBE_ATTEMPTS = 2
DOUBT = (
    "\n\nAn earlier test for this task failed, yet every attempt to change the code found "
    "nothing to change. Work out each expected value step by step from the task's rule "
    "before you write it, and assert only what the task states."
)


def _crash_note(output: str, root: Path, shown: list[str], used: list[str] | None = None) -> str:
    """What a probe's last attempt hit and the code it hit, so the next one builds valid values."""
    if not output:
        return ""
    named = [p for p in used or [] if p not in shown]
    named += [p for p in _traceback_files(root, output, shown) if p not in named]
    return (
        "\n\nYour previous test crashed before reaching its assertion. Fix the test, "
        "not the code: build values the code accepts.\n"
        + output[-2000:]
        + "".join("\n" + _show(root, path) for path in named)
    )


def _traceback_files(root: Path, output: str, shown: list[str]) -> list[str]:
    """Project files a crash passed through that the probe was not shown, nearest first."""
    found: list[str] = []
    for match in TRACEBACK_FILE.finditer(output):
        path = match.group(1).removeprefix("./")
        if path in shown or path in found or path.startswith("../"):
            continue
        if (root / path).is_file() and not is_test(path):
            found.append(path)
    return found[-3:]


def _python_imports(root: Path, source: str) -> list[str]:
    """The project files a Python probe imports from."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.module or node.level:
            continue
        base = node.module.replace(".", "/")
        for path in (f"{base}.py", f"{base}/__init__.py"):
            if (root / path).is_file() and path not in found:
                found.append(path)
    return found


TRACEBACK_FILE = re.compile(r"([\w./-]+\.(?:py|go|ts|tsx|js|mjs)):\d+")


GO_PROBE_SYSTEM = """You write one Go test that passes only when the task is done.

It goes in the same package as the code shown, so it may call unexported
names. Name it TestMimirProbe(t *testing.T). Use the standard library only.
Build any values it needs inline. Assert the behaviour the task asks for,
using the values the task gives. Reply with JSON:
{"test": "<the complete _test.go file, package clause included>"}."""


def _given_values(instruction: str) -> list[str]:
    """The values a task spells out: its quoted strings, or failing those its longer numbers."""
    quoted = [a or b for a, b in re.findall(r"'([^']{2,})'|\"([^\"]{2,})\"", instruction)]
    if quoted:
        return quoted
    return re.findall(r"(?<![\w.])\d{2,}(?:\.\d+)?(?![\w.])", instruction)


async def probe_go(
    router: Any, root: Path, instruction: str, located: Located, python: str, doubt: str = ""
) -> bool | None:
    """The same probe for Go: a temporary test in the package, run once and removed."""
    home = next((p for p in located.editable if p.endswith(".go")), None)
    if home is None:
        return None
    text = (root / home).read_text(encoding="utf-8", errors="replace")
    package = re.search(r"(?m)^package\s+(\w+)", text)
    if package is None:
        return None
    prompt = f"Task:\n{instruction}\n\nPackage {package.group(1)}, file {home}:\n" + "\n".join(
        _show(root, p) for p in located.editable if p.endswith(".go")
    )
    crashed = ""
    for _ in range(PROBE_ATTEMPTS):
        try:
            note = doubt + _crash_note(crashed, root, located.editable)
            replies = await _ask(router, GO_PROBE_SYSTEM, prompt + note, PROBE_SCHEMA, "test", 0.0)
        except (ModelError, ValueError):
            return None
        source = replies[0] if replies and isinstance(replies[0], str) else ""
        if "func TestMimirProbe(" not in source or syntax_problems(source, "go"):
            return None
        given = _given_values(instruction)
        if given and not any(value in source for value in given):
            return None
        defined = {d.name.split(".")[-1] for d in syntax_definitions(text, "go")}
        if not any(re.search(rf"\b{re.escape(name)}\b", source) for name in defined):
            return None
        folder = (root / home).parent
        target = folder / "mimir_probe_test.go"
        target.write_text(source, encoding="utf-8")
        try:
            relative = folder.relative_to(root).as_posix() or "."
            run = await asyncio.to_thread(
                run_suite, root, f"go test ./{relative} -run TestMimirProbe -count=1", python
            )
        finally:
            target.unlink(missing_ok=True)
        if run.passed:
            return True
        if "TestMimirProbe" in run.failing and not BUILD_FAILED.search(run.output):
            return False
        crashed = run.output
    return None


TS_PROBE_SYSTEM = """You write one Node test that passes only when the task is done.

Import test from "node:test" and assert from "node:assert/strict", and import
what it needs from the project with relative paths exactly as the existing
tests do. Build any values inline. Assert the behaviour the task asks for,
using the values the task gives. Reply with JSON: {"test": "<the complete file>"}."""


async def probe_ts(
    router: Any, root: Path, instruction: str, located: Located, python: str, doubt: str = ""
) -> bool | None:
    """The probe for TypeScript and JavaScript: a temporary test, run once, then removed."""
    files = [p for p in located.editable if language_of(p) in JS_LANGUAGES]
    if not files:
        return None
    tests = sorted(p for p in tracked_files(root) if is_test(p) and language_of(p) in JS_LANGUAGES)
    folder = str(Path(tests[0]).parent) if tests else str(Path(files[0]).parent)
    example = (
        (root / tests[0]).read_text(encoding="utf-8", errors="replace")[:1500] if tests else ""
    )
    suffix = ".test.ts" if files[0].endswith((".ts", ".tsx")) else ".test.js"
    target = root / folder / f"mimir_probe{suffix}"
    prompt = (
        f"Task:\n{instruction}\n\nThe test goes at {target.relative_to(root)}.\n\n"
        f"Existing test:\n{example}\n\nCode:\n" + "\n".join(_show(root, p) for p in files)
    )
    language = "typescript" if suffix == ".test.ts" else "javascript"
    defined = {
        d.name.split(".")[-1]
        for p in files
        for d in syntax_definitions((root / p).read_text(encoding="utf-8"), language_of(p) or "")
    }
    crashed = ""
    for _ in range(PROBE_ATTEMPTS):
        try:
            note = doubt + _crash_note(crashed, root, located.editable)
            replies = await _ask(router, TS_PROBE_SYSTEM, prompt + note, PROBE_SCHEMA, "test", 0.0)
        except (ModelError, ValueError):
            return None
        source = replies[0] if replies and isinstance(replies[0], str) else ""
        if "node:test" not in source or syntax_problems(source, language):
            return None
        given = _given_values(instruction)
        if given and not any(value in source for value in given):
            return None
        if not any(re.search(rf"\b{re.escape(n)}\b", source) for n in defined):
            return None
        target.write_text(source, encoding="utf-8")
        try:
            run = await asyncio.to_thread(
                run_suite,
                root,
                f"node --test --test-reporter=tap {target.relative_to(root)}",
                python,
            )
        finally:
            target.unlink(missing_ok=True)
        if run.passed:
            return True
        if run.failing and ("AssertionError" in run.output or "ERR_ASSERTION" in run.output):
            return False
        crashed = run.output
    return None


async def _already_done(decider: Any, instruction: str, root: Path, located: Located) -> bool:
    if decider is None or not getattr(decider, "available", False) or located.new_names:
        return False
    context = (f"Task: {instruction}\n\n" + "\n".join(_show(root, p) for p in located.editable))[
        -6000:
    ]
    choice = Choice(
        "state",
        ("already_done", "needs_change"),
        "Does the code shown already do exactly what the task asks?",
    )
    verdicts = await decide_async(decider, context, [choice])
    verdict = verdicts.get("state")
    return bool(verdict and verdict.choice == "already_done" and verdict.margin >= 0.5)


def symbol_schema(targets: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "changes": {
                "type": "array",
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "enum": targets},
                        "code": {"type": "string"},
                    },
                    "required": ["target", "code"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["changes"],
        "additionalProperties": False,
    }


async def _ask(
    router: Any, system: str, prompt: str, schema: dict[str, Any], key: str, temperature: float
) -> list[Any]:
    response = await router.chat(
        [LLMMessage.system(system), LLMMessage.user(prompt)],
        options=GenerationOptions(
            temperature=temperature,
            max_tokens=3000,
            response_format={"type": "json_schema", "json_schema": {"name": key, "schema": schema}},
        ),
        purpose="coding:edit",
    )
    payload = json.loads(response.content or "{}")
    value = payload.get(key, [])
    if isinstance(value, str):
        return [value]
    return [e for e in value if isinstance(e, dict)]


def _finish(report: Report, root: Path, run: TestRun, outcome: str, reason: str) -> Report:
    report.outcome, report.reason = outcome, reason
    report.files = changed_paths(root)
    report.failing_after = run.failing
    return report


async def run_procedure(
    router: Any,
    root: Path,
    instruction: str,
    *,
    test_command: str = "",
    source_root: Path | None = None,
    decider: Any = None,
    max_rounds: int = MAX_ROUNDS,
    listener: Callable[[dict[str, Any]], None] | None = None,
    context: str = "",
) -> Report:
    """Carry one coding task through the procedure inside a worktree."""
    root = Path(root)
    report = Report(listener=listener)
    python = python_for(root, source_root)
    command = test_command or detect_test_command(root)
    report.test_command = command
    example = example_test(root, instruction) if "pytest" in command else None
    if example is not None:
        command = with_extra_test(command, example)

    started = time.time()
    baseline = (
        await asyncio.to_thread(run_suite, root, command, python)
        if command
        else TestRun(None, [], "", "")
    )
    report.failing_before = baseline.failing
    report.stage("reproduce", started, failing=len(baseline.failing), passed=baseline.passed)

    rename = RENAME.search(instruction)
    removal = REMOVE.search(instruction) if not rename else None
    if (
        removal
        and not re.search(r"[_A-Z]", removal.group(1)[1:])
        and not re.search(r"\b(?:function|method|class|helper|constant)\b", removal.group(0), re.I)
    ):
        removal = None
    if rename:
        started = time.time()
        report.method = "rename"
        old, new = rename.group(1), rename.group(2)
        changed = rename_everywhere(root, old, new)
        run = await asyncio.to_thread(run_suite, root, command, python) if command else baseline
        report.stage("rename", started, files=changed)
        if not changed:
            return _finish(
                report, root, run, "blocked", f"nothing in the repository mentions {old}"
            )
        if run.passed is not False:
            return _finish(
                report, root, run, "done", f"renamed {old} to {new} in {len(changed)} files"
            )
        baseline = run
    elif removal and _grep_word(root, removal.group(1)):
        started = time.time()
        report.method = "remove"
        name = removal.group(1)
        changed, problem = remove_definition(root, name, bool(WITH_TESTS.search(instruction)))
        run = await asyncio.to_thread(run_suite, root, command, python) if command else baseline
        report.stage("remove", started, files=changed, problem=problem)
        if changed and not problem and run.passed is not False:
            return _finish(report, root, run, "done", f"removed {name}")
        if not changed:
            report.method = "edit"
        else:
            baseline = run

    started = time.time()
    located = await asyncio.to_thread(locate, root, instruction, baseline)
    report.method = report.method or "edit"
    report.stage(
        "locate",
        started,
        editable=located.editable,
        reasons=located.reasons,
        new_names=located.new_names,
    )
    if not located.editable and not located.new_names:
        return _finish(
            report,
            root,
            baseline,
            "blocked",
            "could not find the code this task is about; name a file, function or error",
        )

    probe = None
    prober = None
    if not located.new_names and "pytest" in command:
        prober = probe_test
    elif not located.new_names and command.startswith("go test"):
        prober = probe_go
    elif not located.new_names and command.startswith(("npm", "node", "npx", "yarn", "pnpm")):
        prober = probe_ts
    if not baseline.failing and report.method == "edit":
        started = time.time()
        if prober is not None:
            probe = await prober(router, root, instruction, located, python)
        done = probe is True or (
            probe is None and await _already_done(decider, instruction, root, located)
        )
        report.stage("already_done", started, verdict=done, probe=probe)
        if done:
            return _finish(report, root, baseline, "already_done", "the code already does this")

    named = await asyncio.to_thread(named_definitions, root, instruction)
    known = set(tracked_files(root))
    protected = {p for t in report.failing_before if (p := file_of_test(root, t, known))}
    editable = list(located.editable)
    current = working_state(root)
    run, feedback = baseline, []
    best: Candidate | None = None
    for round_number in range(1, max_rounds + 1):
        report.rounds = round_number
        prompt = _prompt(root, instruction, located, editable, run, feedback, round_number, context)
        tried: list[Candidate] = []
        problems_seen: list[str] = []
        no_change = 0
        for sample, (form, temperature) in enumerate(SAMPLES):
            started = time.time()
            targets = symbol_targets(root, [p for p in editable if p not in protected])
            if form == "symbol" and not targets:
                continue
            try:
                if form == "symbol":
                    listing = prompt + "\nTargets:\n" + "\n".join(targets)
                    edits = await _ask(
                        router,
                        SYMBOL_SYSTEM,
                        listing,
                        symbol_schema(targets),
                        "changes",
                        temperature,
                    )
                else:
                    edits = await _ask(router, SYSTEM, prompt, EDIT_SCHEMA, "edits", temperature)
            except (ModelError, ValueError) as exc:
                report.stage(
                    "edit", started, round=round_number, sample=sample, error=str(exc)[:200]
                )
                problems_seen.append(
                    "the reply was not valid JSON; reply with the JSON object only"
                )
                continue
            if form == "symbol":
                changed, problems = apply_symbol_changes(root, edits)
            else:
                changed, problems = apply_model_edits(root, edits, editable, protected)
            broken = syntax_errors(root, changed)
            if not broken:
                changed = drop_noise(root, changed, current)
                problems = [*problems, *drop_duplicates(root, changed)]
                imported = add_missing_imports(root, changed)
                tidy_go(root, changed, current)
                if imported:
                    problems = [*problems, *(f"added a missing import: {i}" for i in imported)]
                if not changed and not problems:
                    no_change += 1
            if broken or not changed:
                problems += [f"syntax error, edit undone: {b}" for b in broken]
                problems_seen += problems or ["no edit was made; the task needs a change"]
                report.stage(
                    "edit",
                    started,
                    round=round_number,
                    sample=sample,
                    edits=len(edits),
                    problems=problems,
                )
                set_state(root, current)
                continue
            trial = (
                await asyncio.to_thread(run_suite, root, command, python)
                if command
                else TestRun(True, [], "", "")
            )
            missing = _undefined(root, located.new_names)
            left = untouched(root, named)
            score = (
                10 * (len(trial.failing) + len(missing))
                + len(left)
                + (500 if trial.passed is None else 0)
            )
            report.stage(
                "check",
                started,
                round=round_number,
                sample=sample,
                edits=len(edits),
                changed=changed,
                failing=len(trial.failing),
                passed=trial.passed,
                problems=problems,
                undefined=missing,
                untouched=left,
            )
            if left:
                problems = [
                    *problems,
                    "the task names " + ", ".join(left) + " but the change leaves it as it was",
                ]
            if trial.passed is not False and not missing and not left:
                return _finish(
                    report,
                    root,
                    trial,
                    "done",
                    "tests pass" if command else "change made, no tests found",
                )
            tried.append(
                Candidate(
                    score, working_state(root), trial, problems, missing, changed, diff_size(root)
                )
            )
            set_state(root, current)
        if not tried:
            unanimous = (
                round_number == 1
                and no_change == len(SAMPLES)
                and baseline.passed
                and not located.new_names
            )
            if unanimous and probe is False and prober is not None:
                started = time.time()
                again = await prober(router, root, instruction, located, python, DOUBT)
                report.stage("reprobe", started, probe=again)
                probe = True if again is True else probe
            if unanimous and probe is not False:
                return _finish(
                    report,
                    root,
                    baseline,
                    "already_done",
                    "every attempt left the behaviour as it was, and the tests pass",
                )
            feedback = list(dict.fromkeys(problems_seen))
            continue
        chosen = min(tried, key=lambda c: c.rank)
        if best is None or chosen.rank < best.rank:
            best = chosen
        if not report.failing_before and any(not is_test(p) for p in chosen.changed):
            set_state(root, chosen.state)
            updates = stale_assertions(root, chosen.run.output)
            if updates:
                started = time.time()
                notes = apply_stale_assertions(root, updates)
                trial = await asyncio.to_thread(run_suite, root, command, python)
                missing = _undefined(root, located.new_names)
                report.stage(
                    "update_assertions",
                    started,
                    updates=notes,
                    failing=len(trial.failing),
                    passed=trial.passed,
                )
                if trial.passed is not False and not missing:
                    return _finish(
                        report,
                        root,
                        trial,
                        "done",
                        "tests pass after updating assertions of the old behaviour: "
                        + "; ".join(notes),
                    )
            set_state(root, current)
        base = chosen if chosen.rank <= best.rank else best
        current = base.state
        set_state(root, current)
        run = base.run
        feedback = list(base.problems)
        if base.missing:
            feedback.append(
                "the task names " + ", ".join(base.missing) + " but nothing defines it yet"
            )
        for blamed in COMPILE_ERROR.findall(run.output):
            if (
                not report.failing_before
                and is_test(blamed)
                and blamed not in editable
                and (root / blamed).exists()
                and blamed not in protected
            ):
                editable.append(blamed)
                feedback.append(
                    f"{blamed} no longer compiles after the change; it passed "
                    "before, so update it to fit the change"
                )
        for test_id in run.failing:
            test_path = file_of_test(root, test_id, known) or test_id.partition("::")[0]
            if (
                not report.failing_before
                and test_path not in editable
                and test_path not in protected
            ):
                editable.append(test_path)
                feedback.append(
                    f"{test_path} was passing before; if it asserts the old behaviour "
                    "the task changes, update the assertion, otherwise fix the code"
                )
        for path in base.changed:
            if path not in editable and (root / path).exists():
                editable.append(path)
    if best is not None:
        set_state(root, best.state)
        run = best.run
        if run.passed and not best.missing:
            names = ", ".join(n for p in best.problems for n in [p] if "leaves it" in p)
            return _finish(report, root, run, "done", f"tests pass; check this: {names}")
    return _finish(
        report,
        root,
        run,
        "blocked",
        f"tests still fail after {report.rounds} rounds" if command else "no change could be made",
    )


__all__ = [
    "Located",
    "Report",
    "TestRun",
    "apply_model_edits",
    "describe_stage",
    "detect_test_command",
    "expectation_gaps",
    "failure_excerpt",
    "is_test",
    "locate",
    "remove_definition",
    "rename_everywhere",
    "run_procedure",
    "run_suite",
]
