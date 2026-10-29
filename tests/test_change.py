"""Change requests in conversation: recognised by shape, answered from the procedure's report."""

from pathlib import Path

import pytest

from mimir.agent.procedure import Report
from mimir.api.assistant import rule_intent
from mimir.api.change import Change, change_markdown, is_change_request
from mimir.eval.tasks import load_tasks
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
