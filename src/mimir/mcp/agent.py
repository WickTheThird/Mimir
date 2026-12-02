"""MIMIR inside a coding agent such as OpenCode: few tools, short answers, code does the reading."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from mimir.agent.procedure import run_procedure
from mimir.api.change import decider_for, task_name
from mimir.build.run import diff_since
from mimir.decide import Choice, decide_async
from mimir.explore.docs import read_docs
from mimir.explore.errors import locate
from mimir.explore.run import runner_tools
from mimir.knowledge import shared_memory
from mimir.knowledge.recall import markdown as recall_markdown
from mimir.knowledge.recall import recall
from mimir.llm.base import GenerationOptions, LLMMessage, ModelError
from mimir.mcp.server import (
    _get_runner,
    _known,
    build_feature_impl,
    investigate_impl,
    map_flow_impl,
)
from mimir.tools.checks import Checks, changed_files, run_checks
from mimir.tools.repo import get_repository_directory
from mimir.worktree import WorktreeError, WorktreeManager

LIMIT = 12000
REVIEW_CHARS = 16000
VERDICTS = ("complete", "missing_part", "regression_risk")
REVIEWER = """\
You review a finished change in a fresh context. You see only the ticket and the diff.
List, briefly, anything the ticket asks for that the diff does not do, and anything the diff
could break. Name files and functions. If nothing is wrong, say "Nothing missing." Do not
rewrite the code and do not praise it."""
_failures: dict[str, list[str]] = {}

INSTRUCTIONS = (
    "MIMIR does the reading so you do not have to. For a ticket: recall first (the operator may "
    "have found the answer before), then plan_ticket. For a vendor API: recall, then docs; never "
    "guess documentation URLs. For a pasted error or stack trace: locate_error. For how a feature "
    "works: map_flow. For pods, logs or anything live: cluster (read-only). To make a change "
    "in one repository: code_change first, which runs a tested fixed procedure. After editing: "
    "check_repo with the ticket, and fix only what it reports. Something a later session should "
    "know and the code does not show: remember."
)


def clip(text: str, limit: int = LIMIT) -> str:
    if len(text) <= limit:
        return text
    return (
        text[:limit] + f"\n\n(showing characters 1 to {limit} of {len(text)}; "
        "ask a narrower question for the rest)"
    )


def with_repo(text: str, repo: str) -> str:
    return text if not repo or repo in text else f"{text}\n\nRepository: {repo}"


async def recall_impl(query: str) -> str:
    return clip(recall_markdown(query, await asyncio.to_thread(recall, query)))


def remember_impl(
    name: str, description: str, text: str, kind: str = "project", repo: str = ""
) -> str:
    root = Path(repo).expanduser() if repo else Path(os.getcwd())
    if not name.strip() or not text.strip():
        return "remember needs a name and the note's text."
    path = shared_memory.remember(Path.home(), root, name, description or name, text, kind)
    return (
        f"Saved {path}. Its line is in the index every later session in {root.resolve()} "
        "starts with, and mimir.recall finds it."
    )


async def docs_impl(question: str, url: str = "") -> str:
    found = await read_docs(question, runner_tools(_get_runner()), url=url)
    return clip(found.markdown())


async def plan_ticket_impl(ticket: str, repo: str = "") -> str:
    if len(ticket.split()) < 8:
        return (
            "plan_ticket needs the ticket's text, not only its number or title: MIMIR cannot "
            "open the ticket tracker. Ask the operator to paste the ticket, then call again."
        )
    bound, error = bound_repo(repo)
    if error:
        return error
    result = await build_feature_impl(
        with_repo(ticket, bound.name if bound else ""), plan_only=True
    )
    return clip(repo_line(bound) + str(result.get("report", "")))


async def map_flow_text(question: str, repo: str = "") -> str:
    bound, error = bound_repo(repo)
    if error:
        return error
    result = await map_flow_impl(with_repo(question, bound.name if bound else ""))
    return clip(repo_line(bound) + str(result.get("report", "")))


def bound_repo(repo: str) -> tuple[Any, str]:
    """The named repository, else the one the session runs in; unknown names are refused."""
    if not repo and not (Path(os.getcwd()) / ".git").exists():
        return None, ""
    try:
        return _resolve_repo(repo), ""
    except Exception as exc:  # noqa: BLE001
        return None, f"No repository `{repo or os.getcwd()}`: {exc}. Pass one of those names."


def repo_line(bound: Any) -> str:
    return (
        f"Repository: {bound.root}\n\n"
        if bound is not None
        else "Repository: chosen from the question's words\n\n"
    )


async def locate_error_impl(text: str) -> str:
    found = await asyncio.to_thread(locate, text, _known())
    return clip(found.markdown() or "No error message or stack frame was found in that text.")


def failure_signature(checks: Checks) -> str:
    """The same failure seen twice: same checks failing with the same output, numbers ignored."""
    failing = [c for c in checks.checks if c.passed is False]
    text = "|".join(f"{c.name}:{re.sub(r'[0-9.]+', '#', c.output)[:600]}" for c in failing)
    return hashlib.sha1(text.encode()).hexdigest()[:16] if failing else ""


def futility(root: Path, checks: Checks) -> str:
    """Two identical failures in a row mean the loop is not getting anywhere."""
    history = _failures.setdefault(str(root), [])
    signature = failure_signature(checks)
    history.append(signature)
    del history[:-3]
    if signature and len(history) >= 2 and history[-1] == history[-2]:
        return (
            "**Stop.** This is the same failure as the last check. Do not try another variation: "
            "report what you tried and what still fails to the operator, and ask how to proceed."
        )
    return ""


async def review(ticket: str, root: Path) -> str:
    """A fresh-context reading of the diff against the ticket; the verdict is a closed choice."""
    run = subprocess.run(
        ["git", "-C", str(root), "diff", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    new = [p for p in changed_files(root) if p not in run.stdout]
    diff = run.stdout + "".join(
        f"\n--- new file {p}\n{(root / p).read_text(errors='replace')[:3000]}" for p in new
    )
    if not diff.strip():
        return "**Review:** there is no change to review."
    runner = _get_runner()
    try:
        response = await runner.router.chat(
            [
                LLMMessage.system(REVIEWER),
                LLMMessage.user(f"Ticket:\n{ticket[:4000]}\n\nDiff:\n{diff[:REVIEW_CHARS]}"),
            ],
            task_class="fast_command",
            options=GenerationOptions(tools=[], temperature=0.0, max_tokens=700),
            purpose="agent:review",
        )
    except ModelError as exc:
        return f"**Review failed:** {exc.message}"
    notes = (response.content or "").strip()
    choice = Choice(
        "verdict",
        VERDICTS,
        "complete: the diff does everything the ticket asks and "
        "breaks nothing; missing_part: some of the ticket is not done; regression_risk: "
        "the diff could break something that worked",
    )
    verdicts = await decide_async(
        decider_for(runner), f"Ticket: {ticket[:1500]}\n\nReview: {notes}", [choice]
    )
    verdict = verdicts.get("verdict")
    label = verdict.choice.replace("_", " ") if verdict is not None else "no verdict"
    cut = " (diff cut for the review)" if len(diff) > REVIEW_CHARS else ""
    return f"**Review: {label}**{cut}\n{notes}"


async def check_repo_impl(path: str = "", tests: bool = True, ticket: str = "") -> str:
    root = Path(path).expanduser() if path else Path(os.getcwd())
    if not (root / ".git").exists():
        return f"`{root}` is not the root of a git repository; pass the repository path."
    checks = await asyncio.to_thread(run_checks, root, tests=tests)
    parts = [checks.markdown()]
    if not checks.passed:
        stop = futility(root.resolve(), checks)
        if stop:
            parts.append(stop)
    else:
        _failures.pop(str(root.resolve()), None)
        if ticket.strip():
            parts.append(await review(ticket, root))
    return clip("\n\n".join(parts))


def _resolve_repo(repo: str) -> Any:
    runner = _get_runner()
    directory = get_repository_directory(runner.settings)
    root = Path(repo).expanduser() if repo else Path(os.getcwd())
    if root.is_dir() and (root / ".git").exists():
        directory.register_session(
            root.resolve().name, root.resolve(), "opened from a coding agent"
        )
        return directory.resolve(root.resolve().name)
    return directory.resolve(repo or None)


async def code_change_impl(instruction: str, repo: str = "", test_command: str = "") -> str:
    """The fixed procedure in its own worktree; blocked means the caller carries on by hand."""
    runner = _get_runner()
    try:
        resolved = _resolve_repo(repo)
    except Exception as exc:  # noqa: BLE001
        return f"No repository `{repo}`: {exc}. Pass the repository path."
    manager = WorktreeManager(runner.settings.home)
    name = task_name(instruction)
    try:
        worktree = manager.find(resolved.root, name)
    except WorktreeError:
        worktree = await asyncio.to_thread(manager.create, resolved.root, name)
    report = await run_procedure(
        runner.router,
        worktree.root,
        instruction,
        test_command=test_command,
        source_root=resolved.root,
        decider=decider_for(runner),
    )
    diff = await asyncio.to_thread(diff_since, worktree)
    parts = [report.markdown()]
    if report.outcome == "blocked":
        parts.append(
            "The fixed procedure could not finish this. Carry on yourself with your own "
            "tools in the repository; nothing was applied."
        )
    if diff.strip():
        parts.append(f"```diff\n{clip(diff, 8000)}\n```")
        parts.append(
            "Nothing is applied yet. To apply it to the checkout:\n```bash\n"
            f"git -C {worktree.root} diff {worktree.base_commit[:12]} | "
            f"git -C {worktree.repo_root} apply\n```"
        )
    return clip("\n\n".join(parts))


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
        """Search what the operator already found: Claude Code, Codex and OpenCode memory notes
        and past session messages. Use first for any ticket, vendor API or error seen before."""
        return await recall_impl(query)

    @server.tool()
    async def remember(
        name: str, description: str, text: str, kind: str = "project", repo: str = ""
    ) -> str:
        """Save one thing a later session should know and could not see in the code: a table's
        quirk, which script does what, a vendor rule, a mistake to avoid. name: a short title;
        description: one line for the index; text: the fact, with why and file:line. Saving the
        same name again replaces the note. kind: project, reference, feedback or user."""
        return remember_impl(name, description, text, kind, repo)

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
    async def code_change(instruction: str, repo: str = "", test_command: str = "") -> str:
        """Make one change in one repository with MIMIR's tested fixed procedure, in a separate
        worktree. Returns the diff and how to apply it. repo: name or path."""
        return await code_change_impl(instruction, repo, test_command)

    @server.tool()
    async def check_repo(path: str = "", tests: bool = True, ticket: str = "") -> str:
        """Run the repo's own linters and tests; returns only what fails. With the ticket text,
        a passing change is also reviewed against it. path: the repository root."""
        return await check_repo_impl(path, tests, ticket)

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
    "code_change_impl",
    "docs_impl",
    "failure_signature",
    "futility",
    "locate_error_impl",
    "plan_ticket_impl",
    "recall_impl",
    "register",
    "remember_impl",
    "with_repo",
]
