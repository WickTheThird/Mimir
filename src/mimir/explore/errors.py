"""A pasted error traced to the code that produces it, by its messages and stack frames."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

STRONG = re.compile(
    r"Traceback \(most recent call last\)|^\s*panic:|\bgoroutine \d+ \[|\blevel=(?:error|fatal)\b|"
    r"\"level\"\s*:\s*\"(?:error|fatal|ERROR|FATAL)\"|\b(?:ERROR|FATAL|CRITICAL)\b|^E\d{4} |"
    r"\b\w+(?:Error|Exception):|^\s+at [\w.$<>]+ \(.*:\d+(?::\d+)?\)|"
    r"\bstatus(?: code)?[ =:]+[45]\d\d\b|\bCrashLoopBackOff\b|\bOOMKilled\b",
    re.M,
)
ERROR_WORDS = re.compile(
    r"(?i)\b(?:error|err|exception|panic|fatal|failed|failure|refused|denied|timed? ?out|"
    r"unavailable|invalid|cannot|can't|unable|not found|nil pointer|deadline exceeded)\b"
)
FIELD = re.compile(r"\"(?:msg|message|error|err|reason)\"\s*:\s*\"((?:[^\"\\]|\\.){6,})\"")
LOGFMT = re.compile(r"\b(?:msg|message|error|err|reason)=(?:\"((?:[^\"\\]|\\.){6,})\"|(\S{6,}))")
EXCEPTION = re.compile(r"^\s*(?:[\w.]+\.)?(\w+(?:Error|Exception)): (.{6,})$")
PREFIXED = re.compile(r"(?i)^.*?\b(?:panic|error|fatal|err)\s*[:=]\s*(.{6,})$")
PREFIX = re.compile(
    r"^\s*(?:\[?\d{4}-\d\d-\d\d[T ][\d:.,]+Z?\]?|\d\d:\d\d:\d\d[.,\d]*|"
    r"[IWEF]\d{4} [\d:.]+ +\d+ [\w.]+:\d+\])?"
    r"\s*(?:\[?(?:ERROR|WARN(?:ING)?|INFO|DEBUG|FATAL|CRITICAL|error|warn|info)\]?:?)?\s*"
)
VARIABLE = re.compile(
    r"\"[^\"]*\"|'[^']*'|`[^`]*`|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|"
    r"\b0x[0-9a-fA-F]+\b|\b[0-9a-f]{12,}\b|\S+@\S+\.\w+|https?://\S+|\[[^\]]*\]|\{[^}]*\}|"
    r"\b\d[\w.:/+-]*|%[-+#0-9.]*[a-zA-Z]|(?:/[\w.-]+){2,}|\b\w+=\S*"
)
PY_FRAME = re.compile(r"File \"([^\"]+)\", line (\d+)")
FRAME = re.compile(
    r"((?:[\w.@-]+/)*[\w.-]+\.(?:go|py|ts|tsx|js|jsx|mjs|java|kt|rb|rs|swift)):(\d+)"
)
EMITS = re.compile(
    r"\b(?:log|logger|logging|slog|zap|klog|console)\b|\berrors?\.(?:New|Wrap\w*)|fmt\.Errorf|"
    r"\braise\b|\bthrow\b|\bpanic\(|\.(?:error|warn|warning|exception|fatal|critical|Error|Warn|Fatal)\w*\(|"
    r"\bnew \w*Error\(|\bHTTPException\("
)
MARKERS = re.compile(r"Traceback \(most recent call last\)|^\s*goroutine \d+ \[|^\s+at ")
VENDORED = (
    ":(exclude)vendor/**",
    ":(exclude)**/vendor/**",
    ":(exclude)**/node_modules/**",
    ":(exclude)third_party/**",
    ":(exclude)**/*.min.js",
)
TESTISH = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec|testdata|fixtures?)/|_test\.go$|(?:^|/)test_\w+\.py$|\.(?:test|spec)\.[jt]sx?$"
)


@dataclass(slots=True)
class Site:
    repo: str
    path: str
    line: int
    text: str
    matched: str
    ref: str
    emits: bool = False

    def cite(self) -> str:
        return f"`{self.repo}` `{self.path}:{self.line}`"


@dataclass(slots=True)
class Located:
    messages: list[str]
    frames: list[tuple[str, int]]
    sites: list[Site]
    searched: list[str]

    def markdown(self) -> str:
        if not self.messages and not self.frames:
            return ""
        refs = sorted({f"`{s.repo}` at {s.ref[:9]}" for s in self.sites})
        if not self.sites:
            asked = ", ".join(f'"{m}"' for m in self.messages[:4])
            frames = ", ".join(f"`{p}:{n}`" for p, n in self.frames[:4])
            what = " and ".join(x for x in (asked, frames) if x)
            return (
                f"**Where this error comes from**\nNo line in {len(self.searched)} repositories "
                f"on this machine produces {what}. The service may not be checked out here, "
                "or the text is built at runtime."
            )
        lines = [f"- {s.cite()} `{s.text.strip()[:160]}` ({s.matched})" for s in self.sites]
        return (
            "**Where this error comes from** (read at " + ", ".join(refs) + ")\n" + "\n".join(lines)
        )


def looks_like_error(text: str) -> bool:
    return bool(STRONG.search(text)) or (bool(ERROR_WORDS.search(text)) and "\n" in text.strip())


def _clean(fragment: str) -> str:
    return re.sub(r"\s+", " ", fragment).strip(" \t:;,.-=>()[]{}'\"")


def fragments(message: str) -> list[str]:
    """The constant parts of one message: what a format string or literal in the code holds."""
    out = []
    for segment in re.split(r":\s+|\s+-\s+|;\s+", message.replace('\\"', '"')):
        for piece in VARIABLE.split(segment):
            piece = _clean(piece)
            words = re.findall(r"[A-Za-z]{2,}", piece)
            if (
                len(piece) >= 10
                and len(words) >= 2
                and sum(map(len, words)) >= 0.6 * len(piece.replace(" ", ""))
            ):
                out.append(piece)
    return out


def messages(text: str, limit: int = 6) -> list[str]:
    """The constant fragments of every error message in the pasted text, longest first."""
    found: list[str] = []
    for raw in text.splitlines():
        if MARKERS.search(raw) or not (STRONG.search(raw) or ERROR_WORDS.search(raw)):
            continue
        candidates = [m.group(1) for m in FIELD.finditer(raw)]
        candidates += [m.group(1) or m.group(2) for m in LOGFMT.finditer(raw)]
        exc = EXCEPTION.match(raw)
        if exc:
            candidates.append(exc.group(2))
        if not candidates:
            prefixed = PREFIXED.match(raw)
            candidates.append(prefixed.group(1) if prefixed else PREFIX.sub("", raw, count=1))
        for candidate in candidates:
            found.extend(fragments(candidate))
    unique = list(dict.fromkeys(found))
    unique = [f for f in unique if not any(f != g and f.lower() in g.lower() for g in unique)]
    return sorted(unique, key=len, reverse=True)[:limit]


def frames(text: str, limit: int = 8) -> list[tuple[str, int]]:
    found = [(m.group(1), int(m.group(2))) for m in PY_FRAME.finditer(text)]
    found += [(m.group(1), int(m.group(2))) for m in FRAME.finditer(text)]
    skip = ("site-packages/", "/usr/lib/", "/usr/local/go/", "runtime/", "node_modules/", "<frozen")
    return list(dict.fromkeys((p, n) for p, n in found if not any(s in p for s in skip)))[:limit]


def _git(root: Path, *args: str, timeout: float = 15.0) -> str:
    try:
        run = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return run.stdout if run.returncode == 0 else ""


def reference(root: Path) -> str:
    for ref in (
        "refs/remotes/origin/HEAD",
        "refs/remotes/origin/main",
        "refs/remotes/origin/master",
        "HEAD",
    ):
        sha = _git(root, "rev-parse", "--verify", "-q", ref + "^{commit}").strip()
        if sha:
            return sha
    return ""


def _grep(repo: str, root: Path, ref: str, found: Sequence[str]) -> list[Site]:
    args = ["grep", "-n", "-I", "-i", "-F"]
    for fragment in found:
        args += ["-e", fragment]
    sites = []
    for line in _git(root, *args, ref, "--", ".", *VENDORED).splitlines():
        parts = line.split(":", 3)
        if len(parts) < 4 or not parts[2].isdigit():
            continue
        path, number, text = parts[1], int(parts[2]), parts[3]
        matched = next((f for f in found if f.lower() in text.lower()), "")
        if matched:
            sites.append(
                Site(repo, path, number, text, f'says "{matched}"', ref, bool(EMITS.search(text)))
            )
    return sites


def _frame_sites(repo: str, root: Path, ref: str, wanted: Sequence[tuple[str, int]]) -> list[Site]:
    files = set(_git(root, "ls-tree", "-r", "--name-only", ref).splitlines())
    sites = []
    for path, number in wanted:
        parts = path.strip("/").split("/")
        match = next(
            ("/".join(parts[i:]) for i in range(len(parts)) if "/".join(parts[i:]) in files), ""
        )
        if not match or (len(match.split("/")) == 1 and len(parts) > 1):
            continue
        lines = _git(root, "show", f"{ref}:{match}").splitlines()
        if 0 < number <= len(lines):
            sites.append(Site(repo, match, number, lines[number - 1], "stack frame", ref, True))
    return sites


def locate(
    text: str, known: dict[str, Path], *, first: Sequence[str] = (), limit: int = 10
) -> Located:
    """Every line in the repositories here that produces the pasted messages or a frame names."""
    wanted, stack = messages(text), frames(text)
    result = Located(wanted, stack, [], [])
    if not wanted and not stack:
        return result
    order = [n for n in first if n in known] + [n for n in known if n not in first]

    def search(name: str) -> tuple[str, list[Site]] | None:
        root = known[name]
        ref = reference(root)
        if not ref:
            return None
        sites = _grep(name, root, ref, wanted) if wanted else []
        return name, sites + (_frame_sites(name, root, ref, stack) if stack else [])

    with ThreadPoolExecutor(max_workers=8) as pool:
        for found in pool.map(search, order):
            if found is not None:
                result.searched.append(found[0])
                result.sites.extend(found[1])
    result.sites.sort(
        key=lambda s: (
            s.matched != "stack frame",
            bool(TESTISH.search(s.path)),
            not s.emits,
            -len(s.matched),
        )
    )
    seen: dict[str, int] = {}
    at: dict[tuple[str, str, int], Site] = {}
    kept = []
    for site in result.sites:
        same = at.get((site.repo, site.path, site.line))
        if same is not None:
            same.matched += f", {site.matched}"
            continue
        seen[site.matched] = seen.get(site.matched, 0) + 1
        if seen[site.matched] <= 3:
            at[(site.repo, site.path, site.line)] = site
            kept.append(site)
    result.sites = kept[:limit]
    return result


__all__ = [
    "Located",
    "Site",
    "fragments",
    "frames",
    "locate",
    "looks_like_error",
    "messages",
    "reference",
]
