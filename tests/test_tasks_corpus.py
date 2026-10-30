"""The coding task corpus: every task solvable, and no task passed by doing nothing."""

import pytest

from mimir.eval.tasks import HELDOUT, HELDOUT2, apply_edits, build_project, grade, load_tasks

MAIN = load_tasks()
TASKS = MAIN + load_tasks(HELDOUT) + load_tasks(HELDOUT2)


def test_the_corpus_is_large_enough_and_every_pair_has_two_sides():
    assert len(MAIN) >= 20
    sides: dict[str, int] = {}
    for t in TASKS:
        assert t.project in ("invoicing", "booking", "stock")
        sides[(t.project, t.pair)] = sides.get((t.project, t.pair), 0) + 1
    assert all(n == 2 for n in sides.values()), sides


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_the_reference_solution_passes(task, tmp_path):
    root = build_project(task, tmp_path)
    apply_edits(root, task.reference)
    failures, _, output = grade(task, root)
    assert failures == [], output


@pytest.mark.parametrize("task", [t for t in TASKS if t.reference], ids=lambda t: t.id)
def test_doing_nothing_fails(task, tmp_path):
    root = build_project(task, tmp_path)
    failures, _, _ = grade(task, root)
    assert failures, "an untouched project passes, so the task measures nothing"


@pytest.mark.parametrize("task", [t for t in TASKS if not t.reference], ids=lambda t: t.id)
def test_a_no_change_task_rejects_a_needless_edit(task, tmp_path):
    root = build_project(task, tmp_path)
    target = root / task.project / "config.py"
    target.write_text(target.read_text() + "\nUNUSED = 1\n")
    failures, _, _ = grade(task, root)
    assert any("lines changed" in f for f in failures)
