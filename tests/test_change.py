"""Change requests in conversation: recognised by shape, answered from the procedure's report."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from mimir.agent.procedure import Report
from mimir.api.assistant import respond, rule_intent
from mimir.api.change import Change, change_markdown, is_change_request
from mimir.eval.builds import load as load_builds
from mimir.eval.tasks import build_project, load_tasks
from mimir.llm.base import ChatResponse, LLMMessage
from mimir.tools.repo import get_repository_directory, reset_repository_directory
from mimir.worktree import TaskWorktree


@pytest.mark.parametrize(
    "text",
    [
        "fix the flaky test in tests/test_store.py",
        "can you fix the VAT rounding",
        "Rename format_minor to format_money everywhere.",
        "get() should raise LookupError instead of KeyError.",
        "tests/test_tax.py is failing. Fix the bug.",
    ],
)
def test_requests_to_change_code_are_changes(text):
    assert is_change_request(text)
    assert rule_intent(text, False) == "change"


@pytest.mark.parametrize(
    "text",
    [
        "why does format_minor fail?",
        "what would we need to change to support EUR credit lines",
        "how should we fix the VAT rounding",
        "the reply should be shorter",
        "where is load_settings defined",
    ],
)
def test_questions_about_code_are_not_changes(text):
    assert not is_change_request(text)
    assert rule_intent(text, True) != "change"


def test_most_benchmark_instructions_are_recognised_by_rule():
    tasks = load_tasks()
    caught = [t.id for t in tasks if rule_intent(t.instruction, False) == "change"]
    assert len(caught) >= len(tasks) - 1


def test_the_answer_is_the_report_the_diff_and_how_to_apply_it(tmp_path):
    worktree = TaskWorktree("t", "mimir/t", tmp_path / "wt", tmp_path / "repo", "abc", 0.0)
    report = Report(
        outcome="done",
        reason="tests pass",
        files=["a.py"],
        failing_before=["tests/test_a.py::test_x"],
        test_command="pytest -q",
    )
    text = change_markdown(Change(report, worktree, "--- a/a.py\n+++ b/a.py\n+x = 1\n"))
    assert text.startswith("**Done.** tests pass")
    assert "1 failing before, 0 failing after" in text
    assert "```diff\n--- a/a.py" in text
    assert (
        f"git -C {Path(tmp_path / 'wt')} diff HEAD | git -C {Path(tmp_path / 'repo')} apply" in text
    )


def test_a_blocked_change_with_no_diff_offers_nothing_to_apply(tmp_path):
    worktree = TaskWorktree("t", "mimir/t", tmp_path / "wt", tmp_path / "repo", "abc", 0.0)
    report = Report(outcome="blocked", reason="could not find the code this task is about")
    text = change_markdown(Change(report, worktree, ""))
    assert text.startswith("**Blocked.**")
    assert "apply" not in text


class OneEdit:
    def __init__(self, edit):
        self.edit = edit

    async def chat(self, messages, options=None, **kwargs):
        key = options.response_format["json_schema"]["name"]
        reply = {"edits": [self.edit]} if key == "edits" else {key: []}
        return ChatResponse(content=json.dumps(reply))


async def test_a_change_request_from_warp_is_made_in_a_worktree_and_answered(settings, tmp_path):
    task = {t.id: t for t in load_tasks()}["fix-vat-truncates"]
    repo = build_project(task, tmp_path / "repos")
    reset_repository_directory()
    get_repository_directory(settings).register_session("invoicing", repo, "benchmark project")
    router = OneEdit(
        {
            "path": "invoicing/tax.py",
            "find": "return int(exact)",
            "replace": "return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP))",
        }
    )
    runner = SimpleNamespace(settings=settings, router=router, registry=None)
    parts = [p async for p in respond([LLMMessage.user(task.instruction)], runner, settings)]
    answer = parts[-1].text
    assert parts[0].text.startswith("Understood as: make a change")
    assert any(p.text.startswith("Ran the tests: 3 failing") for p in parts)
    assert "**Done.** tests pass" in answer
    assert "+    return int(exact.quantize" in answer
    assert (
        subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True
        ).stdout
        == ""
    )
    reset_repository_directory()


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("MSG-2576: bound the opt-out list endpoint", "investigate"),
        ("investigate why ByCustomer is slow", "investigate"),
        ("look into the payments index before we change it", "investigate"),
        ("fix the VAT bug", "change"),
        ("where is vat_for defined", "locate"),
    ],
)
def test_investigation_requests_have_their_own_kind(text, kind):
    assert rule_intent(text, False) == kind


def test_a_long_thread_asking_what_to_reply_is_not_an_investigation():
    thread = "Here is the whole thread from Slack about the migration. " * 8
    assert rule_intent(thread + " what should i reply to him", False) != "investigate"


def test_feature_requests_are_built_and_small_changes_stay_changes():
    kinds = {c.id: rule_intent(c.request, False) for c in load_builds()}
    assert kinds["build-credit-notes"] == "build"
    assert kinds["build-cross-repo-balance"] == "build"
    assert rule_intent("add total_vat to totals.py and show it in render.py", False) == "build"
    assert rule_intent("fix the VAT bug in tax.py", False) == "change"
