"""What each command on this machine accepts, from its own man page and help, cached per binary."""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from mimir.explore.shell import environment

OVERSTRIKE = re.compile(r".\x08")
CLUSTER = re.compile(r"\[-([A-Za-z0-9@]{2,})\]")
FLAG = re.compile(r"(?<![\w-])(--?[A-Za-z0-9?][\w-]*)")
HELP_LIMIT = 120_000
SUBCOMMANDS = {"git", "kubectl", "helm", "docker", "go", "npm", "cargo"}
OFFICIAL = {
    "git": "https://git-scm.com/docs/git-{sub}",
    "kubectl": "https://kubernetes.io/docs/reference/kubectl/generated/kubectl_{sub}/",
    "helm": "https://helm.sh/docs/helm/helm_{sub}/",
}
LINUX_MAN = "https://man7.org/linux/man-pages/man1/{binary}.1.html"
GNU_TOOLS = {
    "sed": "https://www.gnu.org/software/sed/manual/sed.html",
    "grep": "https://www.gnu.org/software/grep/manual/grep.html",
    "awk": "https://www.gnu.org/software/gawk/manual/gawk.html",
    "find": "https://www.gnu.org/software/findutils/manual/html_mono/find.html",
    "bash": "https://www.gnu.org/software/bash/manual/bash.html",
}
ZSH_MANUAL = "https://zsh.sourceforge.io/Doc/Release/zsh_toc.html"


@dataclass(slots=True)
class Machine:
    system: str
    shell: str
    shell_version: str
    flavours: dict[str, str] = field(default_factory=dict)
    versions: dict[str, str] = field(default_factory=dict)

    def notes(self) -> str:
        lines = [f"This machine: {self.system}, shell {self.shell} {self.shell_version}."]
        bsd = sorted(t for t, f in self.flavours.items() if f == "BSD")
        gnu = sorted(t for t, f in self.flavours.items() if f == "GNU")
        if bsd:
            lines.append(f"BSD tools: {', '.join(bsd)}.")
        if gnu:
            lines.append(f"GNU tools: {', '.join(gnu)}.")
        if self.flavours.get("sed") == "BSD":
            lines.append(
                "sed: use -E for extended regex; there is no \\b; "
                "print a range with sed -n '10,40p' file."
            )
        if self.flavours.get("grep") == "BSD":
            lines.append("grep: use -E; for whole words use -w, not \\b.")
        lines.append("git grep -E has no \\b on this kind of build; use -w, or -F for exact text.")
        versions = ", ".join(f"{k} {v}" for k, v in sorted(self.versions.items()) if v)
        if versions:
            lines.append(f"Versions: {versions}.")
        return " ".join(lines)


def _run(argv: list[str], timeout: int = 15) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, env=environment(), check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(argv, 127, "", "")


def flavour(binary: str) -> str:
    if not shutil.which(binary):
        return ""
    out = _run([binary, "--version"])
    text = (out.stdout + out.stderr).lower()
    if "busybox" in text:
        return "BusyBox"
    if "bsd" in text or "apple" in text:
        return "BSD"
    if out.returncode == 0 and ("gnu" in text or "free software foundation" in text):
        return "GNU"
    return "BSD"


def machine() -> Machine:
    shell = Path(os.environ.get("SHELL", "/bin/sh")).name
    version = _run([os.environ.get("SHELL", "/bin/sh"), "--version"]).stdout.splitlines()
    versions = {
        "git": _run(["git", "--version"]).stdout.strip().removeprefix("git version "),
        "kubectl": _first(
            re.findall(r"v\d+\.\d+\.\d+", _run(["kubectl", "version", "--client"]).stdout)
        ),
        "rg": _first(re.findall(r"\d+\.\d+\.\d+", _run(["rg", "--version"]).stdout)),
    }
    return Machine(
        system=f"{platform.system()} {platform.release()}",
        shell=shell,
        shell_version=_first(re.findall(r"\d+\.\d+(?:\.\d+)?", version[0])) if version else "",
        flavours={
            tool: f for tool in ("sed", "grep", "find", "awk", "xargs") if (f := flavour(tool))
        },
        versions={k: v for k, v in versions.items() if v},
    )


def _first(items: list[str]) -> str:
    return items[0] if items else ""


def _key(binary: str, sub: str) -> str:
    path = shutil.which(binary)
    if not path:
        return ""
    real = os.path.realpath(path)
    stat = os.stat(real)
    return hashlib.sha1(f"{real}:{stat.st_mtime_ns}:{stat.st_size}:{sub}".encode()).hexdigest()[:12]


def _clean(text: str) -> str:
    return OVERSTRIKE.sub("", text)


def _gather(binary: str, sub: str) -> str:
    parts: list[str] = []
    if sub and binary == "git":
        parts.append(_run(["git", sub, "-h"]).stdout)
        parts.append(_run(["man", f"git-{sub}"]).stdout)
    elif sub:
        parts.append(_run([binary, sub, "--help"]).stdout)
        if binary == "kubectl":
            parts.append(_run(["kubectl", "options"]).stdout)
    else:
        parts.append(_run(["man", binary]).stdout)
        out = _run([binary, "--help"])
        parts.append(out.stdout or out.stderr)
    return _clean("\n".join(p for p in parts if p))[:HELP_LIMIT]


def help_text(binary: str, sub: str = "", cache: Path | None = None) -> str:
    """The installed command's own documentation; empty if it is not installed."""
    key = _key(binary, sub)
    if not key:
        return ""
    path = cache / f"{binary}{'-' + sub if sub else ''}-{key}.txt" if cache else None
    if path is not None and path.exists():
        return path.read_text(encoding="utf-8", errors="replace")
    text = _gather(binary, sub)
    if path is not None and text:
        path.parent.mkdir(parents=True, exist_ok=True)
        for stale in path.parent.glob(f"{binary}{'-' + sub if sub else ''}-*.txt"):
            stale.unlink(missing_ok=True)
        path.write_text(text, encoding="utf-8")
    return text


def flags(text: str) -> set[str]:
    found = set(FLAG.findall(text))
    for cluster in CLUSTER.findall(text):
        found.update(f"-{letter}" for letter in cluster)
    return found


def subcommand(stage: list[str]) -> str:
    binary = stage[0].rsplit("/", 1)[-1]
    if binary not in SUBCOMMANDS:
        return ""
    return next((a for a in stage[1:] if not a.startswith("-")), "")


def unknown_flags(stage: list[str], text: str) -> list[str]:
    """Flags the installed command does not document; nothing is judged without documentation."""
    if not text:
        return []
    known = flags(text)
    unknown = []
    for argument in stage[1:]:
        if argument == "--":
            break
        if not argument.startswith("-") or argument in ("-", "--"):
            continue
        name = argument.split("=", 1)[0]
        if name in known or re.fullmatch(r"-\d+", name):
            continue
        if name.startswith("--"):
            unknown.append(name)
            continue
        letters = name[1:]
        if all(f"-{letter}" in known for letter in letters):
            continue
        if f"-{letters[0]}" in known and not letters[1:].isalpha():
            continue
        unknown.append(name)
    return unknown


def excerpt(text: str, names: list[str], width: int = 2) -> str:
    lines = text.splitlines()
    kept: list[str] = []
    for name in names:
        stem = name.lstrip("-")[:4]
        for number, line in enumerate(lines):
            if re.search(rf"(?<![\w-])-{{1,2}}{re.escape(stem)}", line):
                kept.extend(lines[max(0, number - 1) : number + width])
                break
    return "\n".join(dict.fromkeys(k.rstrip() for k in kept if k.strip()))[:1200]


def synopsis(text: str) -> str:
    lines = text.splitlines()
    for number, line in enumerate(lines):
        if line.strip().upper() in ("SYNOPSIS", "USAGE:") or line.lower().startswith("usage:"):
            return "\n".join(s.rstrip() for s in lines[number : number + 6] if s.strip())[:600]
    return "\n".join(lines[:6])[:600]


def official(binary: str, sub: str = "", linux: bool = False) -> list[str]:
    """Where the upstream documentation lives, for a command missing here or a Linux target."""
    urls = []
    if sub and binary in OFFICIAL:
        urls.append(OFFICIAL[binary].format(sub=sub))
    if binary == "zsh":
        urls.append(ZSH_MANUAL)
    if linux or not shutil.which(binary):
        if binary in GNU_TOOLS:
            urls.append(GNU_TOOLS[binary])
        urls.append(LINUX_MAN.format(binary=binary))
    return urls


__all__ = [
    "Machine",
    "excerpt",
    "flags",
    "flavour",
    "help_text",
    "machine",
    "official",
    "subcommand",
    "synopsis",
    "unknown_flags",
]
