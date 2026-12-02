"""A repository's own linters and tests, run by code; only the failures come back."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from mimir.agent.procedure import detect_test_command, failure_excerpt, python_for, run_suite

GOEXPERIMENT = re.compile(r"GOEXPERIMENT=([\w,]+)")
GO_TEST = re.compile(r"^\s*(go test[^\n;&|]*)", re.M)
HOST_KEY = re.compile(r"(^|_)HOST$")
PORT_KEY = re.compile(r"(^|_)PORT$")
GOLANGCI_CONFIG = Path(__file__).resolve().parents[3] / "deploy" / "go" / "golangci.yml"
GOLANGCI_OWN = (".golangci.yml", ".golangci.yaml", ".golangci.toml", ".golangci.json")
MIGRATE_INSTALL = (
    "go install -tags postgres github.com/golang-migrate/migrate/v4/cmd/migrate@latest"
)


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

    @property
    def complete(self) -> bool:
        return bool(self.checks) and all(c.passed is not None for c in self.checks)

    def markdown(self) -> str:
        if not self.checks:
            return f"No linter or test command found in `{self.root}`."
        marks = {True: "pass", False: "FAIL", None: "did not run"}
        if not self.passed:
            head = "**Checks fail.**"
        elif not self.complete:
            head = "**Checks incomplete: something did not run, so this is not verified.**"
        else:
            head = "**All checks pass.**"
        lines = [
            head,
            *(f"- {c.name}: {marks[c.passed]} (`{c.command}`, {c.seconds}s)" for c in self.checks),
        ]
        for check in self.checks:
            if check.passed is not True and check.output:
                lines.append(f"\n**{check.name}**\n```\n{check.output}\n```")
        return "\n".join(lines)


@dataclass(slots=True)
class ComposeDatabase:
    image: str
    port: int
    user: str
    password: str
    name: str
    service: str
    runner_env: dict[str, str]
    test_command: str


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


def _run(
    name: str, command: list[str], root: Path, timeout: int, env: dict[str, str] | None = None
) -> Check:
    started = time.time()
    try:
        proc = subprocess.run(
            command,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env={**os.environ, **(env or {})},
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
    if local.exists():
        return str(local)
    found = shutil.which(name)
    if found:
        return found
    for folder in (Path.home() / "go" / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        if (folder / name).exists():
            return str(folder / name)
    return ""


def go_env(root: Path) -> dict[str, str]:
    """The Go experiments the repository builds with, read from its Makefile or Dockerfile."""
    for name in ("Makefile", "Dockerfile"):
        path = root / name
        found = GOEXPERIMENT.search(path.read_text(errors="replace")) if path.exists() else None
        if found:
            return {"GOEXPERIMENT": found.group(1)}
    return {}


def make_target(root: Path, target: str) -> bool:
    makefile = root / "Makefile"
    if not makefile.exists():
        return False
    return (
        re.search(rf"^{re.escape(target)}\s*:", makefile.read_text(errors="replace"), re.M)
        is not None
    )


def _environment(entries: object) -> dict[str, str]:
    if isinstance(entries, dict):
        return {str(k): "" if v is None else str(v) for k, v in entries.items()}
    if isinstance(entries, list):
        return dict(str(e).split("=", 1) for e in entries if "=" in str(e))
    return {}


def compose_database(root: Path) -> ComposeDatabase | None:
    """The Postgres the repository's own test compose file starts, when it has migrations."""
    compose = root / "docker-compose.test.yml"
    if not compose.exists() or not (root / "migrations").is_dir():
        return None
    try:
        services = (yaml.safe_load(compose.read_text(errors="replace")) or {}).get("services") or {}
    except yaml.YAMLError:
        return None
    for name, service in services.items():
        image = str((service or {}).get("image", ""))
        if "postgres" not in image:
            continue
        env = _environment(service.get("environment"))
        runner_env: dict[str, str] = {}
        command = ""
        for other in services.values():
            depends = (other or {}).get("depends_on") or {}
            if name in depends:
                runner_env = _environment(other.get("environment"))
                raw = other.get("command") or ""
                command = "\n".join(raw) if isinstance(raw, list) else str(raw)
        found = GO_TEST.search(command)
        return ComposeDatabase(
            image=image,
            port=5432,
            user=env.get("POSTGRES_USER", "postgres"),
            password=env.get("POSTGRES_PASSWORD", ""),
            name=env.get("POSTGRES_DB", env.get("POSTGRES_USER", "postgres")),
            service=name,
            runner_env=runner_env,
            test_command=uncached(found.group(1).strip() if found else "go test ./..."),
        )
    return None


def uncached(command: str) -> str:
    """Migrations are not Go inputs, so a cached pass could hide a schema change."""
    return command if "-count" in command else command.replace("go test", "go test -count=1", 1)


def database_env(db: ComposeDatabase, port: int) -> dict[str, str]:
    """The test runner's environment, pointed at a container on this machine."""
    env = {}
    for key, value in db.runner_env.items():
        if HOST_KEY.search(key) and value == db.service:
            env[key] = "127.0.0.1"
        elif PORT_KEY.search(key) and value == str(db.port):
            env[key] = str(port)
        elif key != "GOTOOLCHAIN":
            env[key] = value
    return {**env, "PGHOST": "127.0.0.1", "PGPORT": str(port)}


def _docker(*args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=False, timeout=timeout
    )


@contextmanager
def running_database(root: Path, db: ComposeDatabase) -> Iterator[tuple[int, str]]:
    """A throwaway Postgres with the repository's migrations applied; (port, error)."""
    if not shutil.which("docker") or _docker("info", timeout=20).returncode != 0:
        yield 0, "Docker is not running"
        return
    migrate = _binary(root, "migrate")
    if not migrate:
        yield 0, f"the migrate CLI is not installed ({MIGRATE_INSTALL})"
        return
    started = _docker(
        "run",
        "-d",
        "--rm",
        "-e",
        f"POSTGRES_USER={db.user}",
        "-e",
        f"POSTGRES_PASSWORD={db.password}",
        "-e",
        f"POSTGRES_DB={db.name}",
        "-p",
        f"127.0.0.1::{db.port}",
        db.image,
        timeout=300,
    )
    container = started.stdout.strip()
    if started.returncode != 0 or not container:
        yield 0, _tail(started.stderr or started.stdout)
        return
    try:
        mapped = _docker("port", container, f"{db.port}/tcp").stdout.strip().splitlines()
        port = int(mapped[0].rsplit(":", 1)[1]) if mapped else 0
        url = f"postgres://{db.user}:{db.password}@127.0.0.1:{port}/{db.name}?sslmode=disable"
        error = "the database did not accept migrations within 60s"
        deadline = time.time() + 60
        while port and time.time() < deadline:
            run = subprocess.run(
                [migrate, "-database", url, "-path", str(root / "migrations"), "up"],
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
            if run.returncode == 0:
                error = ""
                break
            error = _tail(run.stderr or run.stdout)
            if "connection" not in error and "EOF" not in error and "starting up" not in error:
                break
            time.sleep(2)
        yield port, error
    finally:
        _docker("rm", "-f", container, timeout=60)


def _go_changed(changed: list[str]) -> list[str]:
    return [p for p in changed if p.endswith(".go") and not p.startswith("vendor/")]


def _own_findings(
    name: str, command: list[str], root: Path, timeout: int, env: dict[str, str], files: list[str]
) -> Check:
    """A whole-package tool that fails only on findings in the given files."""
    started = time.time()
    try:
        proc = subprocess.run(
            command,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env={**os.environ, **env},
        )
    except subprocess.TimeoutExpired:
        return Check(
            name, " ".join(command), None, f"exceeded {timeout}s", round(time.time() - started, 1)
        )
    except OSError as exc:
        return Check(name, " ".join(command), None, str(exc), 0.0)
    output = (proc.stdout or "") + (proc.stderr or "")
    own = [line for line in output.splitlines() if line.split(":", 1)[0] in files]
    seconds = round(time.time() - started, 1)
    if proc.returncode != 0 and not own and not re.search(r"^\S+\.go:\d+", output, re.M):
        return Check(name, " ".join(command), None, _tail(output), seconds)
    return Check(name, " ".join(command), not own, "\n".join(own)[-4000:], seconds)


def staticcheck(root: Path, changed: list[str], env: dict[str, str], timeout: int) -> Check | None:
    """staticcheck on the changed packages, failing only on findings in the changed files."""
    binary = _binary(root, "staticcheck")
    go = _go_changed(changed)
    if not binary or not (root / "staticcheck.conf").exists() or not go:
        return None
    packages = sorted({"./" + str(Path(p).parent) for p in go})
    return _own_findings("staticcheck", [binary, *packages], root, timeout, env, go)


def deadcode(root: Path, changed: list[str], env: dict[str, str], timeout: int) -> Check | None:
    """Functions no main package or test reaches, failing only on ones in the changed files."""
    binary = _binary(root, "deadcode")
    go = _go_changed(changed)
    if not binary or not go or not _has_main(root):
        return None
    return _own_findings("deadcode", [binary, "-test", "./..."], root, timeout, env, go)


def _has_main(root: Path) -> bool:
    run = subprocess.run(
        ["go", "list", "-f", "{{.Name}}", "./..."],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    return "main" in run.stdout.split()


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
        golangci = _binary(root, "golangci-lint")
        own = any((root / n).exists() for n in GOLANGCI_OWN)
        if golangci and (own or GOLANGCI_CONFIG.exists()):
            config = [] if own else ["-c", str(GOLANGCI_CONFIG)]
            found.append(
                ("golangci-lint", [golangci, "run", *config, "--new-from-rev=HEAD", "./..."])
            )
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


def _tests(root: Path, command: str, timeout: int, env: dict[str, str]) -> Check:
    run = run_suite(root, command, python_for(root), timeout=timeout, extra_env=env)
    output = "\n".join(run.failing) + "\n" + (failure_excerpt(run.output) or _tail(run.output))
    return Check(
        "tests", run.command, run.passed, "" if run.passed else output.strip(), run.seconds
    )


def run_checks(root: Path, *, tests: bool = True, timeout: int = 600) -> Checks:
    root = Path(root).resolve()
    result = Checks(root, changed_files(root))
    if make_target(root, "check"):
        result.checks.append(_run("make check", ["make", "check"], root, timeout * 2))
        return result
    env = go_env(root) if (root / "go.mod").exists() else {}
    for name, command in linters(root, result.changed):
        result.checks.append(_run(name, command, root, timeout, env))
    lint = (
        staticcheck(root, result.changed, env, timeout)
        if env or (root / "go.mod").exists()
        else None
    )
    if lint is not None:
        result.checks.append(lint)
    dead = deadcode(root, result.changed, env, timeout) if (root / "go.mod").exists() else None
    if dead is not None:
        result.checks.append(dead)
    command = detect_test_command(root) if tests else ""
    if not command:
        return result
    db = compose_database(root) if command.startswith("go ") else None
    if db is None:
        result.checks.append(_tests(root, command, timeout, env))
        return result
    started = time.time()
    with running_database(root, db) as (port, error):
        if error:
            result.checks.append(
                Check(
                    "database",
                    f"{db.image} with migrations/",
                    None,
                    f"{error}; the tests that need the database did not run",
                    round(time.time() - started, 1),
                )
            )
            return result
        result.checks.append(
            Check(
                "database",
                f"{db.image} with migrations/",
                True,
                "",
                round(time.time() - started, 1),
            )
        )
        result.checks.append(
            _tests(root, db.test_command, timeout, {**env, **database_env(db, port)})
        )
    return result


__all__ = [
    "Check",
    "Checks",
    "ComposeDatabase",
    "changed_files",
    "compose_database",
    "database_env",
    "deadcode",
    "go_env",
    "linters",
    "make_target",
    "run_checks",
    "running_database",
    "staticcheck",
]
