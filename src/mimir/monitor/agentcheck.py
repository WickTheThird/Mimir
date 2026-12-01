"""Checks for the local agent stack: are tool calls parsed, and does the prompt cache hit."""

from __future__ import annotations

import json
import re
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {arg: {"type": "string"}},
                "required": [arg],
            },
        },
    }
    for name, description, arg in (
        ("read", "Read a file", "path"),
        ("grep", "Search the code for a pattern", "pattern"),
        ("bash", "Run a shell command", "command"),
        ("edit", "Replace a file's contents", "path"),
        ("recall", "Search past sessions", "query"),
        ("locate_error", "Find the code that raises an error", "text"),
        ("check_repo", "Run the repository's checks", "path"),
    )
]

ASKS = [
    ("Read the file internal/http/server.go", "read"),
    ("Search the code for handleAccountUpdate", "grep"),
    ("Run the tests with go test ./...", "bash"),
    ("What did we find before about the self certify endpoint?", "recall"),
    ('Where does this come from: {"error":"Cloud API sends are blocked"}', "locate_error"),
    ("Run the repository checks in /tmp/repo", "check_repo"),
    ("Look in the code for where PARTNER_REMOVED is handled", "grep"),
    ("Show me cmd/main.go", "read"),
    ("Check git status with a shell command", "bash"),
    ("Find our notes about coexistence sync", "recall"),
]

LEAK = re.compile(
    r"<tool_call>|<function=|\"name\"\s*:\s*\"(?:read|grep|bash|edit|recall|locate_error|check_repo)\""
)


@dataclass(slots=True)
class Probe:
    ask: str
    expected: str
    turn: str
    called: str = ""
    arguments_ok: bool = False
    leaked: bool = False
    error: str = ""
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return (
            self.called == self.expected
            and self.arguments_ok
            and not self.leaked
            and not self.error
        )


@dataclass(slots=True)
class ProbeReport:
    model: str
    probes: list[Probe] = field(default_factory=list)

    def markdown(self) -> str:
        good = sum(p.ok for p in self.probes)
        lines = [f"**Tool calls on `{self.model}`: {good}/{len(self.probes)} correct**"]
        for kind in ("first", "after_tool"):
            group = [p for p in self.probes if p.turn == kind]
            if group:
                lines.append(
                    f"- {kind.replace('_', ' ')} turn: {sum(p.ok for p in group)}/{len(group)}"
                )
        for p in self.probes:
            if not p.ok:
                why = p.error or (
                    "tool call text leaked into the answer"
                    if p.leaked
                    else f"called {p.called or 'nothing'}, expected {p.expected}"
                    if p.called != p.expected
                    else "arguments were not valid JSON"
                )
                lines.append(f"- FAIL ({p.turn}) {p.ask[:60]}: {why}")
        return "\n".join(lines)


def _post(base_url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _grade(probe: Probe, message: dict[str, Any]) -> Probe:
    calls = message.get("tool_calls") or []
    text = (
        (message.get("content") or "")
        + (message.get("reasoning") or "")
        + (message.get("reasoning_content") or "")
    )
    probe.leaked = not calls and bool(LEAK.search(text))
    if calls:
        function = calls[0].get("function") or {}
        probe.called = str(function.get("name", ""))
        try:
            probe.arguments_ok = isinstance(json.loads(function.get("arguments") or "{}"), dict)
        except ValueError:
            probe.arguments_ok = False
    return probe


def probe_tool_calls(base_url: str, model: str, *, timeout: float = 300.0) -> ProbeReport:
    """Each ask once as a first turn, and once right after a tool result, where parsers break."""
    report = ProbeReport(model)
    system = {"role": "system", "content": "You are a coding agent. Use exactly one tool to act."}
    for ask, expected in ASKS:
        for turn in ("first", "after_tool"):
            messages: list[dict[str, Any]] = [system]
            if turn == "after_tool":
                messages += [
                    {"role": "user", "content": "List the files here."},
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "c1",
                                "type": "function",
                                "function": {"name": "bash", "arguments": '{"command": "ls"}'},
                            }
                        ],
                    },
                    {
                        "role": "tool",
                        "tool_call_id": "c1",
                        "content": "cmd/\ninternal/\ngo.mod\nREADME.md",
                    },
                ]
            messages.append({"role": "user", "content": ask})
            probe = Probe(ask, expected, turn)
            started = time.time()
            try:
                reply = _post(
                    base_url,
                    {"model": model, "messages": messages, "tools": TOOLS, "max_tokens": 1024},
                    timeout,
                )
                _grade(probe, reply["choices"][0]["message"])
            except Exception as exc:  # noqa: BLE001
                probe.error = f"{type(exc).__name__}: {exc}"[:200]
            probe.seconds = round(time.time() - started, 1)
            report.probes.append(probe)
    return report


NEW_PROMPT = re.compile(
    r"task (\d+) \| new prompt, n_ctx_slot = \d+, n_keep = \d+, task\.n_tokens = (\d+)"
)
PROMPT_EVAL = re.compile(r"task (\d+) \| prompt eval time =\s+([\d.]+) ms /\s+(\d+) tokens")


@dataclass(slots=True)
class Turn:
    task: int
    prompt: int
    read: int
    seconds: float

    @property
    def reused(self) -> float:
        return 1 - self.read / self.prompt if self.prompt else 0.0


def cache_turns(log: Path, last: int = 30) -> list[Turn]:
    """Per request from Ollama's server log: prompt size, tokens actually read, and how long."""
    sizes: dict[int, int] = {}
    turns = []
    for line in log.read_text(errors="replace").splitlines():
        if match := NEW_PROMPT.search(line):
            sizes[int(match.group(1))] = int(match.group(2))
        elif (match := PROMPT_EVAL.search(line)) and int(match.group(1)) in sizes:
            task = int(match.group(1))
            turns.append(Turn(task, sizes[task], int(match.group(3)), float(match.group(2)) / 1000))
    return turns[-last:]


def cache_markdown(turns: list[Turn]) -> str:
    if not turns:
        return "No completed requests in the Ollama log."
    big = [t for t in turns if t.prompt >= 4000]
    hits = sum(t.reused >= 0.8 for t in big)
    lines = [
        f"**Prompt cache over the last {len(turns)} requests**: {hits}/{len(big)} large prompts "
        "reused at least 80% of their prefix",
        "| prompt tokens | read | reused | seconds |",
        "|---|---|---|---|",
    ]
    lines += [f"| {t.prompt} | {t.read} | {t.reused:.0%} | {t.seconds:.1f} |" for t in turns]
    return "\n".join(lines)


__all__ = ["Probe", "ProbeReport", "Turn", "cache_markdown", "cache_turns", "probe_tool_calls"]
