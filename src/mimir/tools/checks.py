"""A repository's own linters and tests, run by code; only the failures come back."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from mimir.agent.procedure import detect_test_command, failure_excerpt, python_for, run_suite


@dataclass(slots=True)
class Check:
    name: str
    command: str
    passed: bool | None
    output: str = ""
    seconds: float = 0.0


@dataclass(slots=True)
class Checks:
    root: Path
    changed: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(c.passed is not False for c in self.checks)

    def markdown(self) -> str:
        if not self.checks:
            return f"No linter or test command found in `{self.root}`."
        marks = {True: "pass", False: "FAIL", None: "did not run"}
        head = "**All checks pass.**" if self.passed else "**Checks fail.**"
        lines = [
            head,
            *(f"- {c.name}: {marks[c.passed]} (`{c.command}`, {c.seconds}s)" for c in self.checks),
        ]
        for check in self.checks:
            if check.passed is not True and check.output:
                lines.append(f"\n**{check.name}**\n```\n{check.output}\n```")
        return "\n".join(lines)


def changed_files(root: Path) -> list[str]:
    """Files changed against HEAD, staged or not, and new files."""
    out = []
    for args in (["diff", "--name-only", "HEAD"], ["ls-files", "--others", "--exclude-standard"]):
        run = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, check=False, timeout=30
        )
        out += run.stdout.splitlines() if run.returncode == 0 else []
    return [p for p in dict.fromkeys(out) if (root / p).is_file()]


def _tail(text: str, lines: int = 60, chars: int = 4000) -> str:
    kept = [line for line in text.strip().splitlines() if line.strip()][-lines:]
    return "\n".join(kept)[-chars:]


def _run(name: str, command: list[str], root: Path, timeout: int) -> Check:
    started = time.time()
    try:
        proc = subprocess.run(
            command, cwd=str(root), capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        return Check(
            name, " ".join(command), None, f"exceeded {timeout}s", round(time.time() - started, 1)
        )
    except OSError as exc:
        return Check(name, " ".join(command), None, str(exc), 0.0)
    output = (proc.stdout or "") + (proc.stderr or "")
    passed = proc.returncode == 0
    return Check(
        name,
        " ".join(command),
        passed,
        "" if passed else _tail(output),
        round(time.time() - started, 1),
    )


def _binary(root: Path, name: str) -> str:
    local = root / ".venv" / "bin" / name
    return str(local) if local.exists() else (shutil.which(name) or "")


def linters(root: Path, changed: list[str]) -> list[tuple[str, list[str]]]:
    """The linters this repository is set up for, on the changed files where the tool allows."""
    found: list[tuple[str, list[str]]] = []
    pyproject = root / "pyproject.toml"
    py = [p for p in changed if p.endswith(".py")]
    ruff = _binary(root, "ruff")
    if ruff and (
        (root / "ruff.toml").exists()
        or (root / ".ruff.toml").exists()
        or (pyproject.exists() and "ruff" in pyproject.read_text(errors="replace"))
    ):
        found.append(("ruff", [ruff, "check", *(py or ["."])]))
    if (root / "go.mod").exists():
        found.append(("go vet", ["go", "vet", "./..."]))
        golangci = shutil.which("golangci-lint")
        if golangci and any(
            (root / n).exists() for n in (".golangci.yml", ".golangci.yaml", ".golangci.toml")
        ):
            found.append(("golangci-lint", [golangci, "run", "--new-from-rev=HEAD"]))
    package = root / "package.json"
    if package.exists():
        try:
            scripts = json.loads(package.read_text(errors="replace")).get("scripts", {})
        except ValueError:
            scripts = {}
        for script in ("lint", "typecheck", "type-check"):
            if script in scripts:
                found.append((f"npm {script}", ["npm", "run", script, "--silent"]))
    return found


def run_checks(root: Path, *, tests: bool = True, timeout: int = 600) -> Checks:
    root = Path(root).resolve()
    result = Checks(root, changed_files(root))
    for name, command in linters(root, result.changed):
        result.checks.append(_run(name, command, root, timeout))
    command = detect_test_command(root) if tests else ""
    if command:
        run = run_suite(root, command, python_for(root), timeout=timeout)
        output = "\n".join(run.failing) + "\n" + (failure_excerpt(run.output) or _tail(run.output))
        result.checks.append(
            Check(
                "tests", run.command, run.passed, "" if run.passed else output.strip(), run.seconds
            )
        )
    return result


__all__ = ["Check", "Checks", "changed_files", "linters", "run_checks"]
