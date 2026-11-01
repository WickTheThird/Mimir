"""The coding procedure on TypeScript, with Node's own test runner."""

import sys

from mimir.agent.procedure import (
    apply_symbol_changes,
    locate,
    remove_definition,
    rename_everywhere,
    run_suite,
    symbol_targets,
)
from mimir.eval.tasks import TS, build_project, grade, load_tasks

TASKS = {t.id: t for t in load_tasks(TS)}
PYTHON = sys.executable


def project(task_id, tmp_path):
    return build_project(TASKS[task_id], tmp_path)


def test_node_test_failures_are_read_and_the_cart_is_located(tmp_path):
    task = TASKS["ts-fix-total"]
    root = project(task.id, tmp_path)
    baseline = run_suite(root, task.test_command, PYTHON)
    assert baseline.passed is False and baseline.failing
    located = locate(root, task.instruction, baseline)
    assert located.editable[0] == "src/cart.ts", located.reasons


def test_a_test_call_and_its_import_are_removed_with_the_function(tmp_path):
    task = TASKS["ts-remove-legacy"]
    root = project(task.id, tmp_path)
    changed, problem = remove_definition(root, "legacyFormat", with_tests=True)
    assert problem == ""
    assert set(changed) == {"src/money.ts", "test/money.test.ts"}
    assert (
        'import { formatMinor } from "../src/money.ts";'
        in (root / "test/money.test.ts").read_text()
    )
    assert grade(task, root)[0] == []


def test_a_typescript_rename_passes_the_hidden_tests(tmp_path):
    task = TASKS["ts-rename-applycode"]
    root = project(task.id, tmp_path)
    rename_everywhere(root, "applyCode", "applyDiscount")
    assert grade(task, root)[0] == []


def test_a_class_method_is_replaced_by_name(tmp_path):
    task = TASKS["ts-fix-total"]
    root = project(task.id, tmp_path)
    assert "src/cart.ts::Cart.total" in symbol_targets(root, ["src/cart.ts"])
    changed, problems = apply_symbol_changes(
        root,
        [
            {
                "target": "src/cart.ts::Cart.total",
                "code": "total(): number {\n"
                "  return this.lines.reduce((sum, l) => sum + l.unitMinor * l.qty, 0);\n}",
            }
        ],
    )
    assert (changed, problems) == (["src/cart.ts"], [])
    assert grade(task, root)[0] == []
