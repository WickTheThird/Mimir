"""Read-only command lines with bash and zsh quoting, parsed and run without a shell."""

from __future__ import annotations

import glob
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from mimir.models.command import RiskClass
from mimir.redaction import redact
from mimir.safety.risk import classify_argv, classify_kubectl

OUTPUT_LIMIT = 6000
TIMEOUT = 30

READ_TOOLS = frozenset(
    {
        "git",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "sed",
        "awk",
        "find",
        "fd",
        "head",
        "tail",
        "wc",
        "sort",
        "uniq",
        "cut",
        "tr",
        "cat",
        "ls",
        "tree",
        "jq",
        "yq",
        "file",
        "stat",
        "du",
        "basename",
        "dirname",
        "nl",
        "column",
        "comm",
        "diff",
        "xargs",
        "echo",
        "printf",
        "realpath",
        "readlink",
        "uname",
        "which",
        "man",
        "date",
        "kubectl",
        "helm",
        "rev",
        "paste",
    }
)
GIT_READS = frozenset(
    {
        "grep",
        "show",
        "log",
        "diff",
        "ls-tree",
        "ls-files",
        "blame",
        "rev-parse",
        "cat-file",
        "shortlog",
        "describe",
        "for-each-ref",
        "branch",
        "status",
        "remote",
        "rev-list",
        "name-rev",
        "merge-base",
        "show-ref",
        "help",
        "whatchanged",
    }
)
FILE_READERS = frozenset(
    {
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "sed",
        "awk",
        "find",
        "fd",
        "head",
        "tail",
        "wc",
        "cat",
        "ls",
        "tree",
        "jq",
        "yq",
        "file",
        "stat",
        "du",
        "nl",
        "column",
        "comm",
        "diff",
        "sort",
        "uniq",
        "cut",
        "realpath",
        "readlink",
    }
)
FOLLOWING = {"tail": ("-f", "-F", "--follow"), "kubectl": ("--follow", "-w", "--watch")}
PATTERN_FIRST = frozenset({"grep", "egrep", "fgrep", "rg", "sed", "awk", "jq", "yq"})
GREP_VALUES = (
    "-e",
    "-f",
    "--regexp",
    "--file",
    "--include",
    "--exclude",
    "--exclude-dir",
    "-m",
    "--max-count",
    "-A",
    "-B",
    "-C",
)
VALUE_OPTIONS: dict[str, frozenset[str]] = {
    "grep": frozenset(GREP_VALUES),
    "egrep": frozenset(GREP_VALUES),
    "fgrep": frozenset(GREP_VALUES),
    "rg": frozenset(
        {
            "-e",
            "-f",
            "-g",
            "--glob",
            "-t",
            "--type",
            "-T",
            "--type-not",
            "-m",
            "--max-count",
            "-A",
            "-B",
            "-C",
        }
    ),
    "git grep": frozenset({"-e", "-f", "-A", "-B", "-C", "-m", "--max-count", "--max-depth"}),
    "git": frozenset(
        {
            "-n",
            "--max-count",
            "--format",
            "--pretty",
            "--since",
            "--until",
            "--author",
            "--grep",
            "-S",
            "-G",
            "-L",
            "--date",
            "--skip",
            "-U",
        }
    ),
    "sed": frozenset({"-e", "-f", "--expression", "--file", "-l"}),
    "awk": frozenset({"-f", "-v", "-F"}),
    "find": frozenset(
        {
            "-name",
            "-iname",
            "-path",
            "-ipath",
            "-regex",
            "-iregex",
            "-type",
            "-maxdepth",
            "-mindepth",
            "-newer",
            "-size",
            "-mtime",
            "-mmin",
            "-user",
            "-perm",
            "-wholename",
        }
    ),
    "head": frozenset({"-n", "-c"}),
    "tail": frozenset({"-n", "-c"}),
    "sort": frozenset({"-k", "-t", "-o", "--key", "--field-separator"}),
    "cut": frozenset({"-d", "-f", "-c", "-b", "--delimiter", "--fields"}),
    "ls": frozenset({"-I", "--ignore", "--hide"}),
    "tree": frozenset({"-L", "-I", "-P"}),
    "jq": frozenset({"--arg", "--argjson", "--indent"}),
    "yq": frozenset({"-o", "--output-format"}),
    "du": frozenset({"-d", "--max-depth"}),
    "nl": frozenset({"-b", "-s", "-w"}),
    "column": frozenset({"-s", "-t"}),
}
VARIABLE = re.compile(r"\$(\w+)|\$\{(\w+)\}")
GLOB = re.compile(r"[*?\[]")


XARGS_VALUES = frozenset(
    {
        "-I",
        "-i",
        "-n",
        "-P",
        "-L",
        "-l",
        "-d",
        "-E",
        "-e",
        "-s",
        "-a",
        "--max-args",
        "--max-procs",
        "--delimiter",
        "--arg-file",
        "--replace",
        "--max-lines",
    }
)
ENV_VALUES = frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string"})


class Refused(ValueError):
    """A command line that is not run, and why."""


@dataclass(slots=True)
class Token:
    text: str
    globbed: bool = False


@dataclass(slots=True)
class Line:
    stages: list[list[str]]
    quiet: bool = False
    merge: bool = False


@dataclass(slots=True)
class Ran:
    line: str
    code: int
    output: str
    seconds: float
    truncated: bool = False
    stages: list[list[str]] = field(default_factory=list)

    def render(self, limit: int = OUTPUT_LIMIT) -> str:
        text = self.output if len(self.output) <= limit else self.output[:limit] + "\n(cut)"
        status = "" if self.code == 0 else f"(exit {self.code})\n"
        return status + (text or "(no output)")


def _variable(name: str, env: dict[str, str]) -> str:
    return env.get(name, "")


def tokenize(line: str, env: dict[str, str] | None = None) -> list[Token | str]:
    """Words and the operators between them, with bash and zsh quoting rules."""
    env = env if env is not None else dict(os.environ)
    out: list[Token | str] = []
    word: list[str] = []
    started = False
    globbed = False
    index = 0

    def finish() -> None:
        nonlocal word, started, globbed
        if started:
            out.append(Token("".join(word), globbed))
        word, started, globbed = [], False, False

    while index < len(line):
        char = line[index]
        if char in " \t":
            finish()
            index += 1
            continue
        if char == "\n":
            raise Refused("one command line at a time")
        if char == "#" and not started:
            break
        if char == "'":
            end = line.find("'", index + 1)
            if end < 0:
                raise Refused("unclosed single quote")
            word.append(line[index + 1 : end])
            started = True
            index = end + 1
            continue
        if char == '"':
            index += 1
            started = True
            while index < len(line) and line[index] != '"':
                current = line[index]
                if current == "\\" and index + 1 < len(line) and line[index + 1] in '"\\$`':
                    word.append(line[index + 1])
                    index += 2
                    continue
                if current == "`" or line.startswith("$(", index):
                    raise Refused("command substitution is not allowed")
                if current == "$":
                    found = VARIABLE.match(line, index)
                    if found:
                        word.append(_variable(found.group(1) or found.group(2), env))
                        index = found.end()
                        continue
                word.append(current)
                index += 1
            if index >= len(line):
                raise Refused("unclosed double quote")
            index += 1
            continue
        if char == "\\":
            if index + 1 < len(line):
                word.append(line[index + 1])
                started = True
            index += 2
            continue
        if char == "`" or line.startswith("$(", index) or line.startswith("=(", index):
            raise Refused("command substitution is not allowed")
        if char == "$":
            found = VARIABLE.match(line, index)
            if found:
                word.append(_variable(found.group(1) or found.group(2), env))
                started = True
                index = found.end()
                continue
        if char in "|&;<>()":
            operator = char
            while index + len(operator) < len(line) and line[index + len(operator)] in "|&<>":
                operator += line[index + len(operator)]
            if word == ["2"] and started and operator in (">", ">&"):
                word, started = [], False
                rest = line[index + len(operator) :].lstrip()
                target = rest.split(None, 1)[0] if rest.split() else ""
                if operator == ">" and target == "/dev/null":
                    out.append("2>/dev/null")
                elif operator == ">&" and target == "1":
                    out.append("2>&1")
                else:
                    raise Refused("output can only be discarded, never written to a file")
                index = len(line) - len(rest) + len(target)
                continue
            finish()
            out.append(operator)
            index += len(operator)
            continue
        if char == "~" and not started and (index + 1 == len(line) or line[index + 1] in "/ \t"):
            word.append(os.path.expanduser("~"))
            started = True
            index += 1
            continue
        if GLOB.match(char):
            globbed = True
        word.append(char)
        started = True
        index += 1
    finish()
    return out


def parse(line: str, cwd: Path, env: dict[str, str] | None = None) -> Line:
    """A pipeline of words, globs expanded in ``cwd`` the way the shell would."""
    parsed = Line([[]])
    for item in tokenize(line, env):
        if isinstance(item, str):
            if item == "|":
                if not parsed.stages[-1]:
                    raise Refused("a pipe needs a command on each side")
                parsed.stages.append([])
            elif item == "2>/dev/null":
                parsed.quiet = True
            elif item == "2>&1":
                parsed.merge = True
            elif item in (">", ">>", "&>", ">|"):
                raise Refused("writing to a file is not allowed")
            else:
                raise Refused(f"'{item}' is not allowed: one pipeline of read-only commands")
            continue
        if item.globbed:
            matches = sorted(glob.glob(item.text, root_dir=cwd, recursive=True))
            parsed.stages[-1].extend(matches or [item.text])
        else:
            parsed.stages[-1].append(item.text)
    if not parsed.stages[-1]:
        raise Refused("empty command")
    return parsed


def _inside(argument: str, cwd: Path, roots: list[Path]) -> bool:
    if not (argument.startswith(("/", "~")) or ".." in Path(argument).parts):
        return True
    target = (cwd / os.path.expanduser(argument)).resolve()
    return any(target == root or root in target.parents for root in roots)


def paths_of(stage: list[str]) -> list[str]:
    """The arguments that name files; flags, their values and a leading pattern are not."""
    binary = stage[0].rsplit("/", 1)[-1]
    rest = stage[1:]
    key = binary
    if binary == "git":
        subcommand = next((a for a in rest if not a.startswith("-")), "")
        rest = rest[rest.index(subcommand) + 1 :] if subcommand else rest
        key = "git grep" if subcommand == "grep" else "git"
    values = VALUE_OPTIONS.get(key, frozenset())
    explicit = any(
        a in ("-e", "--regexp", "--expression", "-f", "--file")
        or a.startswith(("--regexp=", "--expression="))
        for a in rest
    )
    pattern_first = binary in PATTERN_FIRST or key == "git grep"
    found: list[str] = []
    skip = False
    for argument in rest:
        if skip:
            skip = False
            continue
        if argument == "--":
            continue
        if argument.startswith("-"):
            skip = argument in values
            continue
        if pattern_first and not explicit:
            pattern_first = False
            continue
        found.append(argument)
    return found


def check(
    stage: list[str], cwd: Path, roots: list[Path], tools: frozenset[str] = READ_TOOLS
) -> None:
    """Refuse a stage that is not a read-only tool, writes, follows forever or leaves the repos."""
    binary = stage[0].rsplit("/", 1)[-1]
    if binary not in tools:
        raise Refused(f"{binary} is not one of the read-only tools: {', '.join(sorted(tools))}")
    if binary == "git":
        subcommand = next((a for a in stage[1:] if not a.startswith("-")), "")
        if subcommand not in GIT_READS:
            raise Refused(
                f"git {subcommand or '(none)'} is not a read; use {', '.join(sorted(GIT_READS))}"
            )
        if subcommand in ("branch", "remote") and len(
            [a for a in stage[2:] if not a.startswith("-")]
        ) > (0 if subcommand == "branch" else 1):
            raise Refused(f"git {subcommand} with arguments changes the repository")
    if binary == "kubectl":
        risk, reasons = classify_kubectl(stage)
        if risk.rank > RiskClass.R1.rank:
            raise Refused(f"kubectl: {'; '.join(reasons)}")
        if any(a in ("secret", "secrets") or a.startswith("secret/") for a in stage) and any(
            a.startswith(("-o", "--output")) for a in stage
        ):
            raise Refused("secret contents are never read")
    following = FOLLOWING.get(binary, ()) + (
        ("-f",) if binary == "kubectl" and "logs" in stage else ()
    )
    if any(flag in stage for flag in following):
        raise Refused(f"{binary} would follow forever; read a fixed amount instead")
    if binary in ("xargs", "env"):
        parts = wrapped(stage)
        if len(parts) > 1:
            for part in parts[1:]:
                check(part, cwd, roots, tools)
    risk, reasons = classify_argv(stage)
    if risk.rank > RiskClass.R1.rank:
        raise Refused(f"not read-only: {'; '.join(reasons)}")
    if binary in FILE_READERS or binary == "git":
        for argument in paths_of(stage):
            if not _inside(argument, cwd, roots):
                raise Refused(f"{argument} is outside the repositories being read")


GREPS = frozenset({"grep", "egrep", "fgrep", "rg"})
QUIET_LISTING = (
    "-c",
    "--count",
    "-l",
    "-L",
    "--files-with-matches",
    "--files-without-match",
    "-q",
    "--quiet",
    "-o",
    "--only-matching",
    "-h",
    "--no-filename",
)
SED_RANGE = re.compile(r"^(\d+)(?:,\d+)?p$")


def with_numbers(stage: list[str]) -> None:
    """Add -n to a grep that does not print line numbers, so a fact can cite its line."""
    binary = stage[0].rsplit("/", 1)[-1]
    if binary == "git" and "grep" in stage:
        at = stage.index("grep") + 1
    elif binary in GREPS:
        at = 1
    else:
        return
    rest = stage[at:]
    if any(a in QUIET_LISTING for a in rest) or "-n" in rest or "--line-number" in rest:
        return
    if any(a.startswith("-") and not a.startswith("--") and "n" in a[1:] for a in rest):
        return
    stage.insert(at, "-n")


def range_start(stages: list[list[str]]) -> int:
    """The first line number of a lone sed range, cat or head, whose output carries no numbers."""
    if len(stages) != 1:
        return 0
    stage = stages[0]
    binary = stage[0].rsplit("/", 1)[-1]
    files = [a for a in stage[1:] if not a.startswith("-")]
    if binary == "sed" and "-n" in stage and len(files) == 2:
        found = SED_RANGE.match(files[0])
        return int(found.group(1)) if found else 0
    if binary == "cat" and len(files) == 1 and len(stage) == 2:
        return 1
    if binary == "head" and len(files) in (1, 2) and not any(a == "-c" for a in stage):
        return 1
    return 0


def environment() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        PAGER="cat",
        GIT_PAGER="cat",
        MANPAGER="cat",
        TERM="dumb",
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
        NO_COLOR="1",
    )
    return env


def vet(
    line: str,
    cwd: Path,
    roots: list[Path] | None = None,
    tools: frozenset[str] = READ_TOOLS,
    env: dict[str, str] | None = None,
) -> Line:
    """Parse a line and check every stage; raises Refused before anything runs."""
    resolved = [r.resolve() for r in (roots or [cwd])]
    parsed = parse(line, cwd, env if env is not None else environment())
    for stage in parsed.stages:
        check(stage, cwd, resolved, tools)
    return parsed


def wrapped(stage: list[str]) -> list[list[str]]:
    """A stage and the command it runs, when it is xargs or env, each to be checked on its own."""
    binary = stage[0].rsplit("/", 1)[-1]
    if binary not in ("xargs", "env"):
        return [stage]
    values = XARGS_VALUES if binary == "xargs" else ENV_VALUES
    index = 1
    while index < len(stage):
        argument = stage[index]
        if argument in values:
            index += 2
        elif argument.startswith("-") or (binary == "env" and "=" in argument):
            index += 1
        else:
            break
    inner = stage[index:]
    return [stage[:index], *wrapped(inner)] if inner else [stage]


def run(
    line: str,
    cwd: Path,
    roots: list[Path] | None = None,
    *,
    tools: frozenset[str] = READ_TOOLS,
    timeout: int = TIMEOUT,
    limit: int = OUTPUT_LIMIT * 4,
    numbered: bool = False,
) -> Ran:
    """Check every stage, then run the pipeline as a chain of processes, never through a shell."""
    env = environment()
    parsed = vet(line, cwd, roots, tools, env)
    first = 0
    if numbered:
        for stage in parsed.stages:
            with_numbers(stage)
        first = range_start(parsed.stages)
    started = time.time()
    processes: list[subprocess.Popen[bytes]] = []
    errors = [tempfile.TemporaryFile() for _ in parsed.stages]  # noqa: SIM115
    try:
        previous = None
        for number, stage in enumerate(parsed.stages):
            last = number == len(parsed.stages) - 1
            process = subprocess.Popen(
                stage,
                cwd=cwd,
                env=env,
                stdin=previous.stdout if previous else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT if (last and parsed.merge) else errors[number],
            )
            if previous is not None and previous.stdout is not None:
                previous.stdout.close()
            processes.append(process)
            previous = process
        try:
            data, _ = processes[-1].communicate(timeout=timeout)
            code = processes[-1].returncode
        except subprocess.TimeoutExpired:
            for process in processes:
                process.kill()
            data, code = b"(stopped after the time limit)", 124
        for process in processes[:-1]:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
    except FileNotFoundError as exc:
        raise Refused(f"{exc.filename} is not installed here") from exc
    text = data.decode("utf-8", errors="replace")
    if not parsed.quiet:
        stderr = b""
        for handle in errors:
            handle.seek(0)
            stderr += handle.read(2000)
        if stderr.strip() and (code != 0 or not text.strip()):
            text = (text + "\n" + stderr.decode("utf-8", errors="replace")).strip()
    for handle in errors:
        handle.close()
    if first and code == 0:
        text = "\n".join(f"{first + i}:{row}" for i, row in enumerate(text.splitlines()))
    truncated = len(text) > limit
    return Ran(
        line, code, redact(text[:limit]), round(time.time() - started, 2), truncated, parsed.stages
    )


__all__ = [
    "READ_TOOLS",
    "Line",
    "Ran",
    "Refused",
    "check",
    "parse",
    "run",
    "tokenize",
    "vet",
    "wrapped",
]
