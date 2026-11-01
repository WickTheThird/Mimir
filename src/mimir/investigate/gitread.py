"""Read a repository at a ref without touching its working tree: fetch, show, grep, list, log."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

GREP_LIMIT = 400


@dataclass(frozen=True, slots=True)
class Ref:
    repo: str
    root: Path
    ref: str
    sha: str


def _git(root: Path, *args: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def fetch(root: Path, timeout: int = 45) -> bool:
    """Update the remote-tracking refs only; the checkout and its branch stay as they are."""
    try:
        return _git(root, "fetch", "--quiet", "--prune", "origin", timeout=timeout).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def default_ref(root: Path) -> str:
    head = _git(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD").stdout.strip()
    if head:
        return head.removeprefix("refs/remotes/")
    for candidate in ("origin/main", "origin/master"):
        if _git(root, "rev-parse", "--verify", "--quiet", candidate).returncode == 0:
            return candidate
    return "HEAD"


def resolve(repo: str, root: Path, ref: str | None = None) -> Ref:
    chosen = ref or default_ref(root)
    sha = _git(root, "rev-parse", "--verify", "--quiet", chosen).stdout.strip()
    if not sha:
        chosen, sha = "HEAD", _git(root, "rev-parse", "HEAD").stdout.strip()
    return Ref(repo, Path(root), chosen, sha)


def show(ref: Ref, path: str) -> str | None:
    out = _git(ref.root, "show", f"{ref.sha}:{path}")
    return out.stdout if out.returncode == 0 else None


def ls_files(ref: Ref) -> list[str]:
    return [
        p for p in _git(ref.root, "ls-tree", "-r", "--name-only", ref.sha).stdout.splitlines() if p
    ]


def grep(
    ref: Ref,
    pattern: str,
    *,
    fixed: bool = False,
    word: bool = False,
    ignore_case: bool = False,
    paths: tuple[str, ...] = (),
    limit: int = GREP_LIMIT,
) -> list[tuple[str, int, str]]:
    """Matching lines at the ref, as (path, line, text)."""
    args = ["grep", "-n", "-I", "--no-color"]
    if fixed:
        args.append("-F")
    else:
        args.append("-E")
    if word:
        args.append("-w")
    if ignore_case:
        args.append("-i")
    args += ["-e", pattern, ref.sha, "--", *paths]
    try:
        out = _git(ref.root, *args, timeout=60).stdout
    except subprocess.TimeoutExpired:
        return []
    hits = []
    prefix = f"{ref.sha}:"
    for line in out.splitlines():
        line = line.removeprefix(prefix)
        path, _, rest = line.partition(":")
        number, _, text = rest.partition(":")
        if number.isdigit():
            hits.append((path, int(number), text.strip()[:300]))
        if len(hits) >= limit:
            break
    return hits


def log(ref: Ref, path: str = "", count: int = 5) -> list[dict[str, str]]:
    fmt = "%h%x1f%ad%x1f%an%x1f%s"
    args = ["log", f"-{count}", f"--format={fmt}", "--date=short", ref.sha]
    if path:
        args += ["--", path]
    entries = []
    for line in _git(ref.root, *args).stdout.splitlines():
        sha, date, author, subject = ([*line.split("\x1f"), "", "", "", ""])[:4]
        entries.append({"sha": sha, "date": date, "author": author, "subject": subject})
    return entries


__all__ = ["Ref", "default_ref", "fetch", "grep", "log", "ls_files", "resolve", "show"]
