"""MIMIR behind /v1: understand the question, plan the evidence, gather it, check it, answer."""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mimir.agent.events import AgentEventType
from mimir.agent.ops import OpsAgent
from mimir.agent.procedure import describe_stage
from mimir.api.agent_mode import CLUSTER_TOOLS, pick_repo, repo_words, search_phrase
from mimir.api.agent_mode import _overview as overview
from mimir.api.attachments import read_images
from mimir.api.change import (
    Change,
    change_markdown,
    decider_for,
    is_change_request,
    make_change,
)
from mimir.build import store
from mimir.build.run import PLAN_HEAD, Build
from mimir.build.run import build as build_feature
from mimir.decide import Choice, build_decider, decide_async
from mimir.decide.local import LocalDecider
from mimir.explore.errors import Located, locate, looks_like_error
from mimir.explore.run import Exploration, runner_tools
from mimir.explore.run import explore as explore_flow
from mimir.investigate.claims import Investigation
from mimir.investigate.run import investigate as investigate_code
from mimir.knowledge.operator import OPERATOR
from mimir.knowledge.sweep import brief, continuation
from mimir.llm.base import GenerationOptions, LLMMessage, ModelError
from mimir.logging import get_logger
from mimir.mcp.server import search_code_impl
from mimir.skills.installed import instructions as skill_instructions
from mimir.skills.installed import select as select_skills
from mimir.tools.repo import get_repository_directory
from mimir.tools.trace import (
    answer_markdown,
    code_tokens,
    gap_markdown,
    gap_verdict,
    plan_change,
    plan_markdown,
    repo_shape,
    shape_markdown,
)
from mimir.verify.grounding import check as grounding

log = get_logger(__name__)

INTENTS: tuple[str, ...] = (
    "locate", "trace", "explain", "gap", "scope", "plan", "investigate", "build", "change", "live",
    "draft", "revise", "continue", "chat",
)
INTENT_HELP = {
    "locate": "where something is in the code",
    "trace": "how a feature flows end to end",
    "explain": "what some code or behaviour does, or why",
    "gap": "whether we support or implement something",
    "scope": "what it would take to build or change something",
    "plan": "map a ticket or request into steps in the code, without changing anything yet",
    "proceed": "build the plan from the previous answer",
    "change": "make a change to the code: fix a bug, add, rename or remove something",
    "investigate": "investigate a ticket or request against the code: what exists, what it assumes",
    "build": "build a feature in steps, across files or repositories",
    "live": "what is running or failing in the clusters right now",
    "draft": "write a reply or message for someone",
    "revise": "change, shorten, or double-check the previous answer",
    "continue": "where the operator left off and what is still open",
    "chat": "anything else",
}


@dataclass
class Part:
    kind: str
    text: str


@dataclass
class Turn:
    """What one request is about, decided before any tool runs."""

    question: str
    history: list[tuple[str, str]] = field(default_factory=list)
    intent: str = "chat"
    intent_source: str = "rule"
    tokens: list[str] = field(default_factory=list)
    repo: str | None = None
    evidence: list[str] = field(default_factory=list)
    verdict: list[dict[str, Any]] = field(default_factory=list)
    plan: str = ""
    cited: list[str] = field(default_factory=list)
    steps: int = 0
    change: Change | None = None
    investigation: Investigation | None = None
    build: Build | None = None
    exploration: Exploration | None = None
    ticket: str = ""
    only: set[int] | None = None
    located: Located | None = None
    notes: list[str] = field(default_factory=list)



_R = lambda p: re.compile(p, re.I)  # noqa: E731
RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("live", _R(r"\b(pods?|namespaces?|kubectl|logs?|restart(s|ing)?|crashloop\w*|oom\w*|rollouts?|"
                r"replicas?|(in|on) (prod|dev|staging)\b.*\b(running|deployed|up|down))\b")),
    ("scope", _R(r"\b(scope (it|this|that)?\s*out|scope|what (changes|would it take)|how (would|do|should) (we|i) "
                 r"(build|implement|add)|implementation plan|plan (it|this) out|estimate)\b")),
    ("gap", _R(r"\b(do we (support|implement|have|handle)|(is|are) [\w\s-]{1,40} (supported|implemented)\b|"
               r"does (our|the) (code|service|api|portal) (support|handle|do)|(code|capability) gap|not implemented|missing)\b")),
    ("draft", _R(r"\b(what should (the|my|our) (end |final )?(reply|response|answer)|help us with \d|what should i (reply|say|answer|write|send)|(write|draft|give me) (a|the|my)? ?(reply|response|message|answer)|"
                 r"how (should|do) i (reply|respond)|reply (to|for) (him|her|them))\b")),
    ("trace", _R(r"\b(trace|end to end|end-to-end|walk me through|how does .{0,50} (work|flow))\b")),
    ("explain", _R(r"\b(what does|why does|why is|explain|what is the purpose|how come)\b")),
)
REVISE = _R(r"^\s*(?:(?:ok|okay|so|well|and|alright),?\s+)?(make (it|the reply|this|that)|shorter|smaller|rephrase|reword|simplify|again|"
            r"are you (sure|100|certain)|so (then )?what (exactly )?should|(ok|okay|so),? (then|and)|"
            r"or (we|i) could|(well|but) (he|she|they|we|i) (can|could)|you say)")
LOCATE = _R(r"\b(where|which files?|in what files?|find)\b")
INVESTIGATE = _R(r"^\s*(?:please\s+)?(?:investigate|look into|dig into|check whether|verify (?:that|whether)|"
                 r"ticket\b|[A-Z]{2,6}-\d{2,6}\b)|\b(?:investigate|dig into) (?:this|the) (?:ticket|request)\b")
FILE_PATH = re.compile(r"(?<![\w/.-])[\w/.-]+\.(?:py|go|ts|tsx|js|rs|java|kt|rb|swift|sql)\b")
TICKET = re.compile(r"\b[A-Z]{2,6}-\d{2,6}\b|\b(?:ticket|acceptance criteria)\b")
PLAN = _R(r"\b(?:map|plan|lay out|break down)\b[^.?!\n]{0,40}"
          r"\bwhat (?:we|i|needs?)\b[^.?!\n]{0,30}\b(?:to ?do|chang\w*|build|implement|done)\b|"
          r"\b(?:plan|map) (?:out )?(?:this|the|that) (?:ticket|work|change|feature|story)\b")
TODO = _R(r"\bwhat (?:do|would|will) (?:we|i) (?:have|need) to (?:do|change|build)\b|"
          r"\bwhat (?:we|i) (?:have|need) to ?do\b|"
          r"\bwhat (?:exactly )?is there (?:for (?:us|me) )?to ?do\b")
PROCEED = _R(r"^\s*(?:(?:ok|okay|yes|yep|yeah|sure|great|cool|good|perfect|nice|sounds good|"
             r"looks good|lgtm)[,.!]*\s*)*(?:(?:then|so|now|please)\s+)?"
             r"(?:go ahead|do it|do that|build it|implement it|make (?:it|the changes?)|"
             r"proceed|let'?s (?:do|build) it|ship it|go for it|"
             r"(?:do|build|implement|make) (?:only )?(?P<steps>steps? [\d ,&and]+))\b")
NO_ERROR_LOOKUP = ("draft", "revise", "continue", "plan", "proceed", "build", "change")
CONTINUE = _R(r"^\s*(?:ok\s+|so\s+|hey\s+)?(?:where (?:were|did) we(?: leave off)?|"
              r"where did i leave off|what was i (?:doing|working on)|pick up where|catch me up|"
              r"remind me where|what(?:'s| is) still open)")


def rule_intent(
    question: str, has_history: bool, *, regions: tuple[str, ...] = (), after_plan: bool = False
) -> str | None:
    """High-precision rules; None when the question needs a judgement."""
    q = question.strip()
    if after_plan and len(q) < 200 and PROCEED.search(q):
        return "proceed"
    scopes = "|".join(re.escape(r) for r in (*regions, "prod", "production", "dev", "staging"))
    if re.search(rf"\b(on|in) ({scopes})\b", q, re.I):
        return "live"
    if re.fullmatch(r"(thanks|thank you|thx|cool|great|nice|perfect|ok|okay)[\s!.]*", q, re.I):
        return "chat"
    bare = re.fullmatch(r"(continue|carry on|go on)[\s!.]*", q, re.I)
    if CONTINUE.search(q) or (bare and not has_history):
        return "continue"
    if re.match(r"^(hi|hey|hello|yo|good (morning|afternoon|evening))\b[\s,!.]*(there)?[\s,!.]*(how are you|how's it going|what's up)?[\s?!.]*$", q, re.I):
        return "chat"
    if has_history and len(q) < 220 and REVISE.search(q):
        return "revise"
    if PLAN.search(q) or (TODO.search(q) and (TICKET.search(q) or len(q) > 350)):
        return "plan"
    if re.search(r"\bwhat (exactly )?is there (for (us|me) )?to ?do\b", q, re.I):
        return "scope"
    if INVESTIGATE.search(q):
        return "investigate"
    if is_change_request(q) and not RULES[1][1].search(q):
        files = {m.group(0) for m in FILE_PATH.finditer(q)}
        return "build" if len(q) > 280 or len(files) >= 2 else "change"
    if len(q) > 350 and TICKET.search(q):
        return "investigate"
    for intent, rx in RULES:
        if rx.search(q):
            if intent == "gap" and re.search(r"\bwhere\b", q, re.I):
                continue
            return intent
  
    if LOCATE.search(q):
        return "locate"
    return None


async def classify(turn: Turn, runner: Any) -> None:
    """Rules first, the decision model for the rest, chat when neither is sure."""
    regions = tuple(getattr(getattr(runner.settings, "kubernetes", None), "regions", None) or ())
    turn.ticket = planned(turn.history)
    hit = rule_intent(
        turn.question, bool(turn.history), regions=regions, after_plan=bool(turn.ticket)
    )
    if hit:
        turn.intent, turn.intent_source = hit, "rule"
        if hit == "proceed":
            turn.only = steps_asked(turn.question)
        return
    decider = build_decider(runner.settings, router=runner.router)
    if not getattr(decider, "available", False):
        decider = LocalDecider(runner.router)
    choice = Choice("intent", INTENTS, "What the operator wants: " + "; ".join(f"{k}: {v}" for k, v in INTENT_HELP.items()))
    previous = next((t for r, t in reversed(turn.history) if r == "assistant"), "")
    context = (f"Previous answer (start): {previous[:400]}\n\n" if previous else "") + f"Operator: {turn.question[:2000]}"
    verdicts = await decide_async(decider, context, [choice])
    v = verdicts.get("intent")
    if v and (not v.calibrated or v.margin >= 0.15):
        turn.intent, turn.intent_source = v.choice, getattr(decider, "name", "decider")



def steps_asked(text: str) -> set[int] | None:
    """The step numbers a go-ahead names, or None for the whole plan."""
    asked = PROCEED.search(text.strip())
    steps = asked.group("steps") if asked else None
    return {int(n) for n in re.findall(r"\d+", steps)} if steps else None


def planned(history: list[tuple[str, str]]) -> str:
    """The request behind the latest plan answer, when no build has answered it since."""
    answers = 0
    for index in range(len(history) - 1, -1, -1):
        role, text = history[index]
        if role != "assistant":
            continue
        answers += 1
        head = _strip_trail(text).lstrip()
        if head.startswith(PLAN_HEAD):
            return next((t for r, t in reversed(history[:index]) if r == "user"), "")
        if head.startswith(("**Built.**", "**Partly built.**")) or answers >= 4:
            return ""
    return ""


async def _tool(runner: Any, name: str, args: dict[str, Any]) -> Any:
    spec = runner.registry.get(name)
    return await spec.invoke(args, runner.tool_context(None)) if spec is not None else None


async def gather(turn: Turn, runner: Any, settings: Any) -> AsyncIterator[Part]:
    turn.repo = pick_repo(turn.question, runner)
    turn.tokens = code_tokens(turn.question)
    phrase = search_phrase(turn.question, exclude=repo_words(turn.repo, runner))

    if turn.intent not in NO_ERROR_LOOKUP and looks_like_error(turn.question):
        yield Part("progress", "Finding where this error is raised in the code")
        known = {r.name: r.root for r in get_repository_directory(runner.settings).all()}
        first = [turn.repo] if turn.repo else []
        turn.located = await asyncio.to_thread(locate, turn.question, known, first=first)
        turn.steps += 1
        if turn.located.markdown():
            turn.evidence.append(turn.located.markdown())
    if turn.intent in ("plan", "proceed"):
        async for part in _build(turn, runner):
            yield part
        return
    if turn.intent in ("locate", "explain") and turn.tokens:
        for token in turn.tokens[:2]:
            yield Part("progress", f"Following `{token}` through the code")
            res = await _tool(runner, "trace_symbol", {"symbol": token, "repo": turn.repo})
            turn.steps += 1
            if res is not None and res.ok:
                turn.evidence.append(res.summary)
                return
    if turn.intent == "trace":
        async for part in _explore(turn, runner):
            yield part
        if turn.exploration is not None and turn.exploration.facts:
            return
        turn.exploration = None
    if turn.intent == "trace" or (turn.intent in ("locate", "explain") and phrase):
        yield Part("progress", f"Tracing `{phrase}` from its routes to its workers")
        res = await _tool(runner, "trace_feature", {"feature": phrase, "repo": turn.repo})
        turn.steps += 1
        if res is not None and res.ok and (res.data["routes"] or res.data["states"]):
            turn.evidence.append(answer_markdown(res.data))
            return
    if turn.intent in ("gap", "scope") and _gap_names(turn):
        names = _gap_names(turn)[:6]
        yield Part("progress", "Checking whether " + ", ".join(f"`{n}`" for n in names) + " exist in production code")
        try:
            root = get_repository_directory(runner.settings).resolve(turn.repo).root
            verdicts = gap_verdict(root, names)
            turn.steps += 1
            turn.evidence.append("Implementation check (production code, tests and docs separated):\n" + gap_markdown(verdicts))
            turn.verdict = verdicts
        except Exception as exc:  # noqa: BLE001
            log.warning("gap_verdict_failed", error=str(exc))
    if turn.intent in ("locate", "explain", "trace"):
        names = [phrase]
        for name in [n for n in names if n][:6]:
            yield Part("progress", f"Searching the code for `{name}`")
            found = await search_code_impl(name, turn.repo, limit=20)
            turn.steps += 1
            hits = found.get("matches", [])[:12]
            if hits:
                turn.evidence.append(f"`{name}` appears in:\n" + "\n".join(
                    f"- {m.get('path') or m.get('file')}:{m.get('line')}: {str(m.get('text') or '')[:150]}" for m in hits))
            else:
                turn.evidence.append(f"`{name}`: no match in the repository code (searched: {', '.join(found.get('tried', [])[:4])}).")
    if turn.intent == "scope" and phrase:
      
        yield Part("progress", f"Reading how `{phrase}` is wired today")
        res = await _tool(runner, "trace_feature", {"feature": phrase, "repo": turn.repo})
        turn.steps += 1
        if res is not None and res.ok and (res.data["routes"] or res.data["states"] or res.data["consumers"]):
            turn.evidence.append("Existing implementation of the same subject:\n" + answer_markdown(res.data))
            action = _action(phrase, res.data)
            if action:
                yield Part("progress", f"Planning `{action}` by mirroring what exists")
                root = get_repository_directory(runner.settings).resolve(turn.repo).root
                plan = plan_change(root, res.data, action, repo_shape(root, phrase.split()))
                if plan["steps"]:
                    turn.plan = plan_markdown(plan)
    if turn.intent == "scope":
        yield Part("progress", "Reading how this repository is laid out")
        try:
            root = get_repository_directory(runner.settings).resolve(turn.repo).root
            nouns = [w for w in re.findall(r"[A-Za-z]{4,}", phrase)][:4]
            turn.evidence.append("Repository shape:\n" + shape_markdown(repo_shape(root, nouns)))
            turn.steps += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("repo_shape_failed", error=str(exc))
    if turn.intent in ("gap", "scope") and settings.api.facade_web and runner.registry.get("web_search") is not None:
        query = " ".join(_gap_names(turn)[:2]) + " documentation"
        yield Part("progress", f"Checking external documentation for `{query.strip()}`")
        res = await _tool(runner, "web_search", {"query": query, "max_results": 4})
        turn.steps += 1
        if res is not None and res.ok:
            turn.evidence.append("Documentation:\n" + res.summary[:1500])
    if turn.intent == "live":
        async for part in _live(turn, runner, settings):
            yield part
    if turn.intent == "change":
        async for part in _change(turn, runner):
            yield part
    if turn.intent == "investigate":
        async for part in _investigate(turn, runner):
            yield part
    if turn.intent == "build":
        async for part in _build(turn, runner):
            yield part


async def _investigate(turn: Turn, runner: Any) -> AsyncIterator[Part]:
    """A ticket or request checked against the code: checks by code, readers in parallel."""
    known = {r.name: r.root for r in get_repository_directory(runner.settings).all()}
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    work = asyncio.create_task(
        investigate_code(turn.question, known, router=runner.router, listener=queue.put_nowait))
    while not (work.done() and queue.empty()):
        with contextlib.suppress(TimeoutError):
            entry = await asyncio.wait_for(queue.get(), 0.5)
            yield Part("progress", describe_investigation_stage(entry))
    turn.investigation = work.result()
    turn.steps += len(turn.investigation.stages)


async def _explore(turn: Turn, runner: Any) -> AsyncIterator[Part]:
    """How something works: a map by code, explorer sub-agents per area, every fact cited."""
    known = {r.name: r.root for r in get_repository_directory(runner.settings).all()}
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    work = asyncio.create_task(explore_flow(
        turn.question, known, router=runner.router, home=runner.settings.home,
        decider=decider_for(runner), settings=runner.settings, tools=runner_tools(runner),
        listener=queue.put_nowait))
    while not (work.done() and queue.empty()):
        with contextlib.suppress(TimeoutError):
            entry = await asyncio.wait_for(queue.get(), 0.5)
            yield Part("progress", describe_exploration_stage(entry))
    turn.exploration = work.result()
    turn.steps += len(turn.exploration.stages)


def describe_exploration_stage(entry: dict[str, Any]) -> str:
    name = str(entry.get("stage", ""))
    if name == "scope":
        return "Reading " + (", ".join(entry.get("repos", [])) or "no repository")
    if name == "fetch":
        return "Remote: " + ", ".join(f"{k} {v}" for k, v in entry.get("repos", {}).items())
    if name == "map":
        areas = [a for v in entry.get("areas", {}).values() for a in v]
        return f"Mapped {len(areas)} areas: " + ", ".join(areas[:6])
    if name == "gates":
        return "; ".join(str(v) for k, v in entry.items() if k not in ("stage", "seconds"))
    if name.startswith("explore"):
        return (f"{len(entry.get('explorers', []))} explorers ran {entry.get('commands', 0)} "
                f"commands, {entry.get('facts', 0)} facts on the code")
    if name == "enough":
        return str(entry.get("decision", ""))
    return f"{name} {entry.get('seconds', '')}s"


async def _build(turn: Turn, runner: Any) -> AsyncIterator[Part]:
    """A plan, or a feature built: one worker per repository, each step reported."""
    known = {r.name: r.root for r in get_repository_directory(runner.settings).all()}
    home = runner.settings.home
    request = turn.ticket if turn.intent == "proceed" and turn.ticket else turn.question
    kept = store.load(home, request) if turn.intent == "proceed" else None
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    work = asyncio.create_task(build_feature(
        request, known, router=runner.router, home=home, decider=decider_for(runner),
        listener=queue.put_nowait, plan_only=turn.intent == "plan",
        plan=kept[0] if kept else None, subpaths=kept[1] if kept else None, only=turn.only))
    while not (work.done() and queue.empty()):
        with contextlib.suppress(TimeoutError):
            entry = await asyncio.wait_for(queue.get(), 0.5)
            yield Part("progress", describe_build_stage(entry))
    turn.build = work.result()
    turn.steps += len(turn.build.stages)
    if turn.intent == "plan" and turn.build.plan is not None and turn.build.plan.steps:
        repos = turn.build.investigation.repos if turn.build.investigation else []
        store.save(home, turn.build.plan, {r["name"]: r.get("subpath", "") for r in repos})


def describe_build_stage(entry: dict[str, Any]) -> str:
    name = entry.get("stage")
    if name == "investigate":
        return f"Investigated: {', '.join(entry.get('repos', [])) or 'no repository'}"
    if name == "plan":
        if entry.get("reused"):
            return f"Building the plan from before: {entry.get('steps', 0)} steps"
        return f"Planned {entry.get('steps', 0)} steps"
    if name == "acceptance":
        return "Wrote acceptance tests for " + (", ".join(entry.get("written", [])) or "none")
    if name == "step":
        return f"Step {entry.get('id')} in {entry.get('repo')}: {entry.get('status')}"
    if name == "accept":
        return f"Acceptance in {entry.get('repo')}: {'pass' if entry.get('passes') else 'fail'}"
    return "Verified every repository"


def describe_investigation_stage(entry: dict[str, Any]) -> str:
    name = entry.get("stage")
    if name == "plan":
        return f"Planned {len(entry.get('checks', []))} checks"
    if name == "scope":
        return "Reading " + (", ".join(entry.get("repos", [])) or "no repository")
    if name == "checks":
        return f"Ran {entry.get('ran', 0)} checks: {entry.get('holds', 0)} hold, {entry.get('absent', 0)} absent"
    if name == "read":
        return f"{entry.get('readers', 0)} readers found {entry.get('facts', 0)} facts"
    return "Writing the overview"


async def _change(turn: Turn, runner: Any) -> AsyncIterator[Part]:
    """A change request: the procedure in a fresh worktree, its steps as progress."""
    yield Part("progress", "Making the change in a separate worktree")
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    work = asyncio.create_task(make_change(runner, turn.repo, turn.question, queue.put_nowait))
    while not (work.done() and queue.empty()):
        with contextlib.suppress(TimeoutError):
            yield Part("progress", describe_stage(await asyncio.wait_for(queue.get(), 0.5)))
    turn.change = work.result()
    turn.steps += len(turn.change.report.stages)


def _action(phrase: str, trace_data: dict[str, Any]) -> str | None:
    """The verb being added to something that exists: 'cancel currency migration' -> 'cancel'."""
    words = phrase.lower().split()
    if len(words) < 2:
        return None
    routes = " ".join(r["text"].lower() for r in trace_data.get("routes", []))
    first = words[0]
    return first if first not in routes and first != trace_data.get("term", "").lower() else None


def _gap_names(turn: Turn) -> list[str]:
    """What to look for: identifiers and API-shaped words the operator typed; the phrase only if none."""
    api = re.findall(r"\b[a-z]+(?:_[a-z]+){1,}\b", turn.question)
    named = list(dict.fromkeys([*turn.tokens, *api]))
    if named:
        return named
    phrase = search_phrase(turn.question, exclude=())
    return [phrase] if phrase else []


async def _live(turn: Turn, runner: Any, settings: Any) -> AsyncIterator[Part]:
    """Cluster questions: the read-only ops loop, its trail as progress, its result as evidence."""
    agent = OpsAgent(
        router=runner.router, registry=runner.registry, tool_context=runner.tool_context(None),
        settings=settings, environment=None,
        tools=tuple(t for t in CLUSTER_TOOLS if runner.registry.get(t) is not None),
        task_class="fast_command", max_steps=settings.api.facade_agent_max_steps,
    )
    async for event in agent.run(turn.question):
        if event.type is AgentEventType.TOOL_START:
            target = ", ".join(str(v) for k, v in (event.arguments or {}).items()
                               if k in ("name_contains", "pod", "name", "context", "namespace", "environment") and v)
            yield Part("progress", _label(event.tool) + (f" ({target})" if target else ""))
        elif event.type is AgentEventType.TOOL_END and event.result is not None:
            turn.steps += 1
            head = (event.result.summary or "").strip().splitlines()
            turn.evidence.append(f"{event.tool}: {head[0] if head else ''}\n{(event.result.summary or '')[:1200]}")


_LABELS = {"find_workloads": "Looking for the workload across clusters", "list_workloads": "Listing workloads",
           "summarise_pod_health": "Checking pod health", "get_logs": "Reading logs", "get_events": "Reading events",
           "describe_resource": "Describing the resource", "get_current_context": "Checking the kube context",
           "get_resource_usage": "Checking resource usage", "get_rollout_status": "Checking the rollout"}


def _label(tool: str) -> str:
    return _LABELS.get(tool, tool.replace("_", " ").capitalize())



SCREENSHOT_ONLY = "Read this screenshot: what does it show, and what is wrong?"

SYSTEM = """\
You are MIMIR, a senior engineer's assistant for the operator's own services. Answer the
operator's latest message in the context of the whole conversation.

Rules:
- Ground every claim about the code or the clusters in the EVIDENCE below. Cite file:line
  exactly as it appears there. Never invent a file, function, route or number.
- If the evidence does not settle something, say so in one line instead of guessing.
- An implementation check table in the evidence is computed from the code and is authoritative:
  "implemented" means production code does it, whatever tests or mocks say. It is shown to the
  operator above your answer, so do not restate it; give the conclusion and what it means.
- For a change plan, follow the patterns the evidence shows (how routes are registered, how
  handlers and workers are named and structured, the next migration number). List the changes
  file by file. Write code only if asked.
- Match the size the conversation asks for. A request to shorten means shorten.
- When asked to draft a reply, write only the reply, ready to paste.
- Plain language. No preamble, no restating the question.
"""


def _repo_root(turn: Turn, runner: Any) -> Path | None:
    try:
        return get_repository_directory(runner.settings).resolve(turn.repo).root if turn.repo else None
    except Exception:  # noqa: BLE001
        return None


def _system(turn: Turn, runner: Any) -> str:
    """The answer prompt, with the operator profile and any skill the message names."""
    profile = OPERATOR.current(runner.settings)
    root = _repo_root(turn, runner)
    parts = [SYSTEM]
    if profile:
        parts.append("ABOUT THE OPERATOR (from their own memory and sessions):\n"
                     + brief(profile, root or Path.home(), budget=2500))
    skills = skill_instructions(select_skills(OPERATOR.skills, turn.question))
    if skills:
        parts.append(skills)
    return "\n\n".join(parts)


def _continuation(turn: Turn, runner: Any) -> str:
    profile = OPERATOR.current(runner.settings)
    if not profile:
        return "No profile yet: the first sweep of memory and sessions is running or found nothing."
    root = _repo_root(turn, runner)
    if root is None:
        projects = list(profile.get("projects", {}))
        root = Path(projects[0]) if projects else Path.home()
    return continuation(profile, root)


def conversation(messages: list[Any], *, budget: int = 14000) -> tuple[str, list[tuple[str, str]]]:
    """The latest user message in full, and earlier turns newest first until the budget runs out."""
    turns = [(getattr(m, "role", ""), (getattr(m, "content", "") or "").strip()) for m in messages]
    turns = [(r, t) for r, t in turns if r in ("user", "assistant") and t]
    if not turns or turns[-1][0] != "user":
        return "", []
    question, earlier, used = turns[-1][1], [], len(turns[-1][1])
    for role, text in reversed(turns[:-1]):
        text = text if role == "user" else _strip_trail(text)[:3000]
        if used + len(text) > budget:
            break
        earlier.insert(0, (role, text))
        used += len(text)
    return question, earlier


def _strip_trail(text: str) -> str:
    """An earlier MIMIR answer, without its progress header."""
    return re.sub(r"^\*Worked for [^\n]*\n+", "", text)


def _no_code(text: str, question: str) -> str:
    """Code blocks out of a plan unless the operator asked for code."""
    if re.search(r"\b(code|snippet|example|write it|implement it)\b", question, re.I):
        return text
    return re.sub(r"```.*?```\n?", "", text, flags=re.S).strip()


async def answer(turn: Turn, runner: Any, *, brief: bool = False) -> str:
    msgs = [LLMMessage.system(_system(turn, runner))]
    for role, text in turn.history:
        msgs.append(LLMMessage.user(text) if role == "user" else LLMMessage.assistant(text))
    evidence = "\n\n".join(turn.evidence) or "(no tools were needed for this message)"
    ask = (f"{turn.question}\n\nThe computed plan below will be shown under your text. In three to five "
           f"sentences, say what the change does and the one or two things most likely to go wrong. No code, "
           f"no file list.") if brief else turn.question
    msgs.append(LLMMessage.user(f"{ask}\n\nEVIDENCE (kind of question: {turn.intent}):\n{evidence[:12000]}"))
    try:
        response = await runner.router.chat(msgs, task_class="fast_command",
                                            options=GenerationOptions(tools=[], temperature=0.0, max_tokens=1400),
                                            purpose=f"facade:{turn.intent}")
    except ModelError as exc:
        return f"(the model failed: {exc.message})"
    return (response.content or "").strip()


def check(turn: Turn, text: str) -> str:
    """Name anything the answer cites that the evidence never showed."""
    if turn.intent in ("draft", "revise", "chat") or not turn.evidence:
        return text
    seen = "\n".join(turn.evidence) + "\n" + "\n".join(t for _, t in turn.history)
    g = grounding(text, seen, asked=turn.question)
    if g.ok:
        return text
    return text + "\n\n_Not found in the evidence, verify before relying on: " + ", ".join(f"`{u}`" for u in g.ungrounded[:6]) + "_"


async def respond(messages: list[Any], runner: Any, settings: Any) -> AsyncIterator[Part]:
    """Every request ends with exactly one answer part, whatever fails on the way."""
    started = time.time()
    answered = False
    intent = "?"
    try:
        async for part in _respond(messages, runner, settings):
            if part.kind == "progress" and part.text.startswith("Understood as:"):
                intent = part.text
            answered = answered or part.kind == "answer"
            yield part
    except Exception as exc:
        log.exception("assistant_failed")
        yield Part("answer", f"MIMIR hit an error answering this: {type(exc).__name__}: {exc}")
        answered = True
    finally:
        log.info("assistant_request", intent=intent, seconds=round(time.time() - started, 2), answered=answered)
    if not answered:
        yield Part("answer", "MIMIR finished without an answer; the server log has the details.")


async def _respond(messages: list[Any], runner: Any, settings: Any) -> AsyncIterator[Part]:
    started = time.time()
    last = next((m for m in reversed(messages) if getattr(m, "role", "") == "user"), None)
    images = list(getattr(last, "images", None) or [])
    if images and last is not None and not (getattr(last, "content", "") or "").strip():
        messages = [*messages[: messages.index(last)], LLMMessage.user(SCREENSHOT_ONLY)]
    question, history = conversation(messages)
    if not question:
        yield Part("answer", "No question found in the conversation.")
        return
    turn = Turn(question=question, history=history)
    if images:
        yield Part("progress", f"Reading the screenshot{'s' if len(images) > 1 else ''}")
        seen, note = await read_images(runner.router, runner.settings, images)
        if seen:
            turn.question = f"{question}\n\n[Text read from the attached screenshot]\n{seen}"
        if note:
            turn.notes.append(note)
    try:
        await classify(turn, runner)
    except Exception as exc:  # noqa: BLE001
        log.warning("classify_failed", error=str(exc))
        turn.intent, turn.intent_source = "chat", "fallback"
    yield Part("progress", f"Understood as: {INTENT_HELP[turn.intent]}")
    try:
        async for part in gather(turn, runner, settings):
            yield part
    except Exception as exc:
        log.exception("assistant_gather_failed")
        turn.evidence.append(f"(gathering failed: {type(exc).__name__}: {exc})")

    def head() -> str:
        notes = "".join(f"\n\n_{n}_" for n in turn.notes)
        return f"*Worked for {time.time() - started:.0f}s*{notes}\n\n"

    if turn.intent == "continue":
        yield Part("answer", head() + _continuation(turn, runner))
        return
    for computed in (turn.build, turn.investigation, turn.exploration):
        if computed is not None:
            yield Part("answer", head() + computed.markdown())
            return
    if turn.change is not None:
        yield Part("answer", head() + change_markdown(turn.change))
        return
    deterministic = turn.intent in ("locate", "trace") and turn.evidence and turn.evidence[0].startswith(("**", "`"))
    if deterministic:
        yield Part("progress", "Writing a short overview")
        overview = await _overview(turn, runner)
        text = (overview + "\n\n" if overview else "") + "\n\n".join(turn.evidence)
    elif turn.intent == "scope" and turn.plan:
        yield Part("progress", "Writing a short summary of the plan")
        turn.evidence.append(turn.plan)
        summary = _no_code(check(turn, await answer(turn, runner, brief=True)), turn.question)
        text = summary + "\n\n" + turn.plan
    elif turn.intent == "gap" and turn.verdict:
        yield Part("progress", "Writing the answer")
        text = gap_markdown(turn.verdict) + "\n\n" + check(turn, await answer(turn, runner))
    else:
        yield Part("progress", "Writing the answer")
        text = check(turn, await answer(turn, runner))
        if turn.intent == "scope":
            text = _no_code(text, turn.question)
    if turn.located is not None and turn.located.sites and not deterministic:
        text = text + "\n\n" + turn.located.markdown()
    yield Part("answer", head() + text)


async def _overview(turn: Turn, runner: Any) -> str:
    return await overview(runner, turn.question, "\n\n".join(turn.evidence))


__all__ = [
    "INTENTS", "Part", "Turn", "classify", "conversation", "planned", "respond", "rule_intent",
    "steps_asked",
]
