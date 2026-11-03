"""The feature corpus: every feature solvable, and none passed by doing nothing."""

import pytest

from mimir.eval.builds import apply_reference, grade, load, references
from mimir.eval.investigations import build_repos

CASES = load()
REFERENCES = references()


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_the_reference_passes_the_hidden_tests(case, tmp_path):
    known = build_repos(case.projects, tmp_path)
    for project, edits in REFERENCES[case.id].items():
        apply_reference(known[project], edits)
    assert grade(case, known) == []


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_doing_nothing_fails(case, tmp_path):
    known = build_repos(case.projects, tmp_path)
    assert grade(case, known)
