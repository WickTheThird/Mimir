"""MIMIR inside a coding agent such as OpenCode: few tools, short answers, code does the reading."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from mimir.explore.docs import read_docs
from mimir.explore.errors import locate
from mimir.explore.run import runner_tools
from mimir.knowledge.recall import markdown as recall_markdown
from mimir.knowledge.recall import recall
from mimir.mcp.server import (
    _get_runner,
    _known,
    build_feature_impl,
    investigate_impl,
    map_flow_impl,
)
from mimir.tools.checks import run_checks

LIMIT = 12000

INSTRUCTIONS = (
    "MIMIR does the reading so you do not have to. For a ticket: recall first (the operator may "
    "have found the answer before), then plan_ticket. For a vendor API: recall, then docs; never "
    "guess documentation URLs. For a pasted error or stack trace: locate_error. For how a feature "
    "works: map_flow. For pods, logs or anything live: cluster (read-only). After editing: "
    "check_repo, and fix only what it reports."
)


def clip(text: str, limit: int = LIMIT) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n\n(cut at {limit} characters)"


def with_repo(text: str, repo: str) -> str:
    return text if not repo or repo in text else f"{text}\n\nRepository: {repo}"


async def recall_impl(query: str) -> str:
    return clip(recall_markdown(query, await asyncio.to_thread(recall, query)))


async def docs_impl(question: str, url: str = "") -> str:
    found = await read_docs(question, runner_tools(_get_runner()), url=url)
    return clip(found.markdown())


async def plan_ticket_impl(ticket: str, repo: str = "") -> str:
    if len(ticket.split()) < 8:
        return (
            "plan_ticket needs the ticket's text, not only its number or title: MIMIR cannot "
            "open the ticket tracker. Ask the operator to paste the ticket, then call again."
        )
    result = await build_feature_impl(with_repo(ticket, repo), plan_only=True)
    return clip(str(result.get("report", "")))


async def map_flow_text(question: str, repo: str = "") -> str:
    result = await map_flow_impl(with_repo(question, repo))
    return clip(str(result.get("report", "")))


async def locate_error_impl(text: str) -> str:
    found = await asyncio.to_thread(locate, text, _known())
    return clip(found.markdown() or "No error message or stack frame was found in that text.")


async def check_repo_impl(path: str = "", tests: bool = True) -> str:
    root = Path(path).expanduser() if path else Path(os.getcwd())
    if not (root / ".git").exists():
        return f"`{root}` is not the root of a git repository; pass the repository path."
    return clip((await asyncio.to_thread(run_checks, root, tests=tests)).markdown())


async def cluster_impl(
    question: str, context: str | None = None, namespace: str | None = None
) -> str:
    view = await investigate_impl(question, context, namespace)
    if not view.get("answer"):
        return f"No answer: {view.get('error', 'the investigation produced nothing')}"
    parts = [str(view["answer"])]
    for key, title in (
        ("observed_facts", "Observed"),
        ("unverified", "Not verified"),
        ("next_steps", "Next steps"),
    ):
        if view.get(key):
            parts.append(f"**{title}**\n" + "\n".join(f"- {x}" for x in view[key]))
    return clip("\n\n".join(parts))


def register(server: Any) -> Any:
    @server.tool()
    async def recall(query: str) -> str:
        """Search what the operator already found: their Claude Code and Codex memory notes and
        past session messages. Use first for any ticket, vendor API or error seen before."""
        return await recall_impl(query)

    @server.tool()
    async def docs(question: str, url: str = "") -> str:
        """Read outside documentation from real pages, official sources first. Pass url to read a
        known page. A page that fails is reported as failed; never invent what it says."""
        return await docs_impl(question, url)

    @server.tool()
    async def plan_ticket(ticket: str, repo: str = "") -> str:
        """Check a ticket against the code and plan the steps per file, changing nothing. Takes
        minutes. ticket: the full ticket text as pasted, never only its number. repo: the
        repository name, when the ticket does not say."""
        return await plan_ticket_impl(ticket, repo)

    @server.tool()
    async def map_flow(question: str, repo: str = "") -> str:
        """Map how something works across the repositories, every fact cited at file:line.
        Takes a minute or two."""
        return await map_flow_text(question, repo)

    @server.tool()
    async def locate_error(text: str) -> str:
        """Find the lines of code that raise a pasted error, log line or stack trace, in every
        repository on this machine at origin's latest commit."""
        return await locate_error_impl(text)

    @server.tool()
    async def check_repo(path: str = "", tests: bool = True) -> str:
        """Run the repository's own linters (on changed files where possible) and tests; returns
        only what fails. path: the repository root."""
        return await check_repo_impl(path, tests)

    @server.tool()
    async def cluster(
        question: str, context: str | None = None, namespace: str | None = None
    ) -> str:
        """Answer a question about the live Kubernetes clusters with read-only commands only."""
        return await cluster_impl(question, context, namespace)

    return server


__all__ = [
    "INSTRUCTIONS",
    "check_repo_impl",
    "clip",
    "cluster_impl",
    "docs_impl",
    "locate_error_impl",
    "plan_ticket_impl",
    "recall_impl",
    "register",
    "with_repo",
]
