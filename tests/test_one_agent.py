"""One agent for every turn: a ticket planned, "do it" built, errors and screenshots read."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import mimir.api.assistant as assistant
from mimir.api.assistant import PROCEED, planned, respond, rule_intent
from mimir.api.attachments import NO_VISION, read_images
from mimir.api.openai_facade import ChatMessagePayload
from mimir.build import store
from mimir.build.plan import BuildPlan, Step
from mimir.build.run import PLAN_HEAD, Build, needed
from mimir.explore.errors import frames, locate, looks_like_error, messages
from mimir.llm.base import ChatResponse, LLMMessage
from mimir.tools.repo import get_repository_directory, reset_repository_directory

TICKET = (
    "this is the ticket, lets map what we have todo inside this repo\n\n"
    "MSG-4821: Block Cloud API sends while a coexistence number is onboarding.\n"
    "Acceptance criteria: sends return 409 with the state name."
)
GO_ERROR = (
    "E1110 09:12:01.123 1 sync.go:158] sync claim failed: Meta returned an empty sync request ID\n"
    "goroutine 1 [running]:\n"
    "/go/src/app/internal/sync/sync.go:4 +0x1a"
)


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "app"
    files = {
        "internal/sync/sync.go": (
            "package sync\n\nfunc claim() error {\n"
            '\treturn fmt.Errorf("Meta returned an empty sync request ID")\n}\n'
        ),
        "internal/sync/sync_test.go": '// "Meta returned an empty sync request ID"\n',
        "vendor/x/y.go": 'var e = "Meta returned an empty sync request ID"\n',
        "api/app/worker.py": "def run():\n    raise ValueError('invalid checkpoint value')\n",
    }
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    git(root.parent, "init", "-q", "-b", "main", str(root))
    git(root, "add", ".")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "app")
    return root


@pytest.mark.parametrize(
    "text, intent",
    [
        (TICKET, "plan"),
        ("lets map what we have to do for the coexistence send block", "plan"),
        ("plan out this ticket please", "plan"),
        ("what would we need to change to support EUR credit lines", None),
        ("so what exactly is there for us todo?", "scope"),
        ("lets check kubectl this service to see why this error is happening", "live"),
    ],
)
def test_the_operators_own_phrasings_route_by_rule(text, intent):
    assert rule_intent(text, False) == intent


@pytest.mark.parametrize(
    "text, steps",
    [
        ("ok do it", None),
        ("great, go ahead", None),
        ("yes build it", None),
        ("do step 2", "step 2"),
        ("ok then do steps 1 and 3", "steps 1 and 3"),
    ],
)
def test_go_ahead_after_a_plan_builds_it(text, steps):
    assert rule_intent(text, True, after_plan=True) == "proceed"
    assert PROCEED.search(text).group("steps") == steps
    assert rule_intent(text, True) != "proceed"


def test_the_plan_behind_a_go_ahead_is_the_latest_one_not_yet_built():
    plan = f"*Worked for 9s*\n\n{PLAN_HEAD} 2 steps in `app`."
    history = [("user", "ticket text"), ("assistant", plan)]
    assert planned(history) == "ticket text"
    assert planned([*history, ("user", "what does step 2 touch?"), ("assistant", "it")]) == (
        "ticket text"
    )
    assert planned([*history, ("user", "do it"), ("assistant", "**Built.** 2 of 2")]) == ""
    assert planned([("user", "hi"), ("assistant", "hello")]) == ""


def test_one_step_brings_the_steps_it_depends_on():
    steps = [
        Step(1, "app", "a.go", "", "one"),
        Step(2, "app", "b.go", "", "two", depends_on=[1]),
        Step(3, "app", "c.go", "", "three"),
    ]
    assert [s.id for s in needed(steps, {2})] == [1, 2]
    assert [s.id for s in needed(steps, None)] == [1, 2, 3]
    assert [s.id for s in needed(steps, {9})] == []


def test_a_plan_is_kept_between_turns_by_its_request(tmp_path):
    plan = BuildPlan("the ticket", [Step(1, "app", "a.go", "Fn", "do it", status="done")], ["x"])
    store.save(tmp_path, plan, {"app": "api"})
    kept, subpaths = store.load(tmp_path, "  the   ticket ")
    assert kept.steps[0].instruction == "do it" and kept.steps[0].status == "pending"
    assert subpaths == {"app": "api"} and kept.problems == ["x"]
    assert store.load(tmp_path, "another ticket") is None


def test_a_plan_answer_says_nothing_changed_and_how_to_go_on():
    result = Build(
        "t", plan=BuildPlan("t", [Step(1, "app", "a.go", "Fn", "add Fn")]), planning=True
    )
    text = result.markdown()
    assert (
        text.startswith(PLAN_HEAD)
        and "Nothing is changed yet" in text
        and "1. `app` `a.go` Fn: add Fn" in text
    )
    assert Build("t", planning=True).markdown().startswith("**No plan.**")


def test_error_messages_lose_their_variable_parts():
    text = (
        '{"level":"error","msg":"send failed",'
        '"error":"Cloud API sends are blocked in \\"X\\" state for 12345"}'
    )
    assert looks_like_error(text)
    assert messages(text) == ["Cloud API sends are blocked in", "send failed"]
    assert messages(
        "Traceback (most recent call last):\nValueError: invalid checkpoint value 42"
    ) == ["invalid checkpoint value"]
    assert frames('File "/app/api/app/worker.py", line 2, in run') == [
        ("/app/api/app/worker.py", 2)
    ]
    assert not looks_like_error("how does the coexistence flow work")


def test_a_pasted_error_is_traced_to_the_line_that_raises_it(repo):
    found = locate(GO_ERROR, {"app": repo})
    assert [(s.path, s.line) for s in found.sites] == [
        ("internal/sync/sync.go", 4),
        ("internal/sync/sync_test.go", 1),
    ]
    assert "stack frame" in found.sites[0].matched and "says" in found.sites[0].matched
    text = locate("ValueError: invalid checkpoint value 7", {"app": repo}).markdown()
    assert "`api/app/worker.py:2`" in text
    missing = locate("ERROR: nothing in this repo says this sentence", {"app": repo})
    assert not missing.sites and "No line in 1 repositories" in missing.markdown()


def test_images_reach_the_model_as_content_parts():
    payload = ChatMessagePayload(
        role="user",
        content=[
            {"type": "text", "text": "why"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        ],
    )
    message = payload.to_llm()
    assert message.content == "why" and message.images == ["data:image/png;base64,AAAA"]
    assert message.to_openai()["content"][1]["image_url"]["url"] == "data:image/png;base64,AAAA"
    assert LLMMessage.user("plain").to_openai()["content"] == "plain"


class Router:
    def __init__(self):
        self.calls = []

    async def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if kwargs.get("task_class") == "vision":
            return ChatResponse(content="panic: Meta returned an empty sync request ID")
        return ChatResponse(content="The claim fails because Meta sent no request ID.")


async def test_a_screenshot_is_read_only_by_a_configured_vision_model(settings):
    router = Router()
    assert await read_images(router, settings, ["data:x"]) == ("", NO_VISION)
    settings.models.profiles["see"] = settings.models.profiles["fast"].model_copy(
        update={"alias": "see"}
    )
    settings.models.routing.vision = "see"
    text, note = await read_images(router, settings, ["data:x"])
    assert "empty sync request ID" in text and not note
    assert router.calls[0][0][0].images == ["data:x"]


@pytest.fixture
def runner(settings, repo):
    get_repository_directory(settings).register_session("app", repo, "a test project")
    yield SimpleNamespace(
        settings=settings, router=Router(), registry=SimpleNamespace(get=lambda name: None)
    )
    reset_repository_directory()


async def _answer(runner, messages):
    parts = [p async for p in respond(messages, runner, runner.settings)]
    return parts, parts[-1].text


async def test_a_pasted_error_brings_the_raising_line_into_the_answer(runner, monkeypatch):
    async def no_search(*args, **kwargs):
        return {"matches": [], "tried": []}

    monkeypatch.setattr(assistant, "search_code_impl", no_search)
    parts, text = await _answer(runner, [LLMMessage.user("why is this happening\n" + GO_ERROR)])
    assert any(p.text == "Finding where this error is raised in the code" for p in parts)
    assert "`app` `internal/sync/sync.go:4`" in text


async def test_a_screenshot_without_a_vision_model_is_said_not_dropped(runner, monkeypatch):
    async def no_search(*args, **kwargs):
        return {"matches": [], "tried": []}

    monkeypatch.setattr(assistant, "search_code_impl", no_search)
    shot = LLMMessage(role="user", content="", images=["data:image/png;base64,AAAA"])
    parts, text = await _answer(runner, [shot])
    assert any(p.text == "Reading the screenshot" for p in parts)
    assert NO_VISION in text


async def test_a_ticket_is_planned_then_built_from_the_same_plan(runner, monkeypatch):
    calls = []

    async def fake_build(request, known, **kwargs):
        calls.append((request, kwargs))
        steps = [Step(1, "app", "a.go", "Fn", "add Fn"), Step(2, "app", "b.go", "", "call Fn", [1])]
        plan = kwargs["plan"] or BuildPlan(request, steps)
        return Build(request, plan=plan, planning=kwargs["plan_only"])

    monkeypatch.setattr(assistant, "build_feature", fake_build)
    parts, first = await _answer(runner, [LLMMessage.user(TICKET)])
    assert parts[0].text.startswith("Understood as: map a ticket")
    assert calls[0][1]["plan_only"] and PLAN_HEAD in first
    assert store.load(runner.settings.home, TICKET) is not None

    history = [LLMMessage.user(TICKET), LLMMessage.assistant(first)]
    _, built = await _answer(runner, [*history, LLMMessage.user("ok do it")])
    request, kwargs = calls[1]
    assert request == TICKET and not kwargs["plan_only"] and kwargs["only"] is None
    assert [s.id for s in kwargs["plan"].steps] == [1, 2]
    assert built.split("\n\n", 1)[1].startswith(("**Built.**", "**Partly built.**"))

    await _answer(runner, [*history, LLMMessage.user("do step 2")])
    assert calls[2][1]["only"] == {2}
