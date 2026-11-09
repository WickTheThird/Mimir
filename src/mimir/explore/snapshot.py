"""A read-only copy of a repository at its remote commit, and a fetch when the remote is stale."""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from mimir.investigate.gitread import fetch

STALE_HOURS = 6.0


@dataclass(slots=True)
class Freshness:
    fetched: bool
    age_hours: float | None
    note: str


def _git(root: Path, *args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _git_dir(root: Path) -> Path:
    found = _git(root, "rev-parse", "--git-common-dir").stdout.strip()
    path = Path(found) if found else root / ".git"
    return path if path.is_absolute() else (root / path).resolve()


def freshen(root: Path, stale_hours: float = STALE_HOURS) -> Freshness:
    """Fetch the remote when its last fetch is older than ``stale_hours``; code decides."""
    marker = _git_dir(root) / "FETCH_HEAD"
    age = (time.time() - marker.stat().st_mtime) / 3600 if marker.exists() else None
    if age is not None and age < stale_hours:
        return Freshness(False, round(age, 1), f"fetched {age:.1f}h ago")
    if not _git(root, "remote").stdout.strip():
        return Freshness(False, age, "no remote")
    if fetch(root):
        return Freshness(True, 0.0, "fetched now")
    stale = f"{age:.1f}h" if age is not None else "an unknown time"
    return Freshness(False, age, f"fetch failed; reading the remote as of {stale} ago")


def snapshot(home: Path, name: str, root: Path, sha: str) -> Path:
    """A detached worktree at ``sha``, reused for the same commit; the checkout is untouched."""
    base = home / "explore" / "snapshots"
    path = base / f"{name}-{sha[:12]}"
    if (path / ".git").exists():
        return path
    base.mkdir(parents=True, exist_ok=True)
    pattern = re.compile(rf"^{re.escape(name)}-[0-9a-f]{{12}}$")
    for old in base.iterdir():
        if pattern.match(old.name) and old != path:
            _git(root, "worktree", "remove", "--force", str(old))
            shutil.rmtree(old, ignore_errors=True)
    _git(root, "worktree", "prune")
    out = _git(root, "worktree", "add", "--detach", "--quiet", str(path), sha, timeout=600)
    if out.returncode != 0:
        raise RuntimeError(
            f"could not make a copy of {name} at {sha[:12]}: {out.stderr.strip()[:300]}"
        )
    return path


__all__ = ["Freshness", "freshen", "snapshot"]
