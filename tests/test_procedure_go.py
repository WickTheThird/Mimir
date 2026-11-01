"""The coding procedure on Go: located, edited by symbol, checked, tidied and graded like Python."""

import json
import sys

import pytest

from mimir.agent.procedure import (
    apply_symbol_changes,
    drop_noise,
    file_of_test,
    locate,
    probe_go,
    remove_definition,
    rename_everywhere,
    run_suite,
    symbol_targets,
    syntax_errors,
    tidy_go,
    tracked_files,
)
from mimir.eval.tasks import GO, build_project, grade, load_tasks
from mimir.llm.base import ChatResponse

TASKS = {t.id: t for t in load_tasks(GO)}
PYTHON = sys.executable


def project(task_id, tmp_path):
    return build_project(TASKS[task_id], tmp_path)


def test_a_failing_go_test_is_found_and_names_its_package(tmp_path):
    task = TASKS["go-fix-format-padding"]
    root = project(task.id, tmp_path)
    baseline = run_suite(root, task.test_command, PYTHON)
    assert "TestFormatMinor" in baseline.failing
    assert file_of_test(root, "TestFormatMinor", set(tracked_files(root))) == "money/money_test.go"
    located = locate(root, task.instruction, baseline)
    assert located.editable[0] == "money/money.go", located.reasons


@pytest.mark.parametrize(
    ("task_id", "first"),
    [
        ("go-fix-next-year", "numbering/numbering.go"),
        ("go-feature-customer-case", "store/store.go"),
        ("go-feature-summary-count", "report/report.go"),
    ],
)
def test_go_tasks_locate_the_right_package(task_id, first, tmp_path):
    root = project(task_id, tmp_path)
    located = locate(root, TASKS[task_id].instruction, run_suite(root, "go test ./...", PYTHON))
    assert first in located.editable[:2], located.reasons


def test_a_go_method_and_its_test_are_removed_by_code(tmp_path):
    task = TASKS["go-remove-legacy"]
    root = project(task.id, tmp_path)
    changed, problem = remove_definition(root, "LegacyTotal", with_tests=True)
    assert problem == ""
    assert set(changed) == {"store/store.go", "store/store_test.go"}
    assert "is deprecated" not in (root / "store/store.go").read_text()
    assert grade(task, root)[0] == []


def test_a_go_rename_passes_the_hidden_tests(tmp_path):
    task = TASKS["go-rename-format"]
    root = project(task.id, tmp_path)
    rename_everywhere(root, "FormatMinor", "FormatMoney")
    assert grade(task, root)[0] == []


def test_symbol_targets_and_a_method_replaced_by_name(tmp_path):
    root = project("go-feature-customer-case", tmp_path)
    targets = symbol_targets(root, ["store/store.go"])
    assert "store/store.go::Store.ByCustomer" in targets
    code = (
        "func (s *Store) ByCustomer(customer string) []Invoice {\n"
        "\tvar out []Invoice\n\tfor _, inv := range s.byNumber {\n"
        "\t\tif strings.EqualFold(inv.Customer, customer) {\n"
        "\t\t\tout = append(out, inv)\n\t\t}\n\t}\n"
        "\tsort.Slice(out, func(i, j int) bool { return out[i].Number < out[j].Number })\n"
        "\treturn out\n}"
    )
    changed, problems = apply_symbol_changes(
        root, [{"target": "store/store.go::Store.ByCustomer", "code": code}]
    )
    assert (changed, problems) == (["store/store.go"], [])
    tidy_go(root, changed, {})
    assert '"strings"' in (root / "store/store.go").read_text()
    assert syntax_errors(root, changed) == []
    assert grade(TASKS["go-feature-customer-case"], root)[0] == []


def test_a_broken_go_edit_is_a_syntax_error(tmp_path):
    root = project("go-fix-next-year", tmp_path)
    target = root / "numbering/numbering.go"
    target.write_text(target.read_text().replace("highest := 0", "highest := 0 {"))
    assert syntax_errors(root, ["numbering/numbering.go"])


def test_a_cosmetic_go_edit_is_undone(tmp_path):
    root = project("go-format-already", tmp_path)
    target = root / "money/money.go"
    original = target.read_text()
    target.write_text(original.replace("// FormatMinor renders", "// FormatMinor shows"))
    assert drop_noise(root, ["money/money.go"], {}) == []
    assert target.read_text() == original


class Probe:
    def __init__(self, test):
        self.test = test

    async def chat(self, messages, options=None, **kwargs):
        return ChatResponse(content=json.dumps({"test": self.test}))


GO_PROBE = """package report

import (
\t"testing"

\t"example.com/ledger/store"
)

func TestMimirProbe(t *testing.T) {
\ts := store.New()
\t_ = s.Add(store.Invoice{Number: "INV-2026-001", Customer: "Acme", Minor: 100})
\tgot := Summary(s, "Acme")
\tif got[len(got)-1] != "Invoices 2" {
\t\tt.Fatalf("got %v", got)
\t}
}
"""


async def test_a_go_probe_runs_in_the_package_and_leaves_nothing_behind(tmp_path):
    task = TASKS["go-feature-summary-count"]
    root = project(task.id, tmp_path)
    located = locate(root, task.instruction, run_suite(root, task.test_command, PYTHON))
    assert await probe_go(Probe(GO_PROBE), root, task.instruction, located, PYTHON) is False
    assert not (root / "report" / "mimir_probe_test.go").exists()
    vague = GO_PROBE.replace('"Invoices 2"', '"Total €1.00"')
    assert await probe_go(Probe(vague), root, task.instruction, located, PYTHON) is None


def test_a_build_that_fails_counts_as_failing(tmp_path):
    root = project("go-fix-next-year", tmp_path)
    target = root / "numbering/numbering.go"
    target.write_text(target.read_text().replace("highest := 0", "highest := undefinedName"))
    run = run_suite(root, "go test ./...", PYTHON)
    assert run.passed is False
    assert "build:example.com/ledger/numbering" in run.failing
