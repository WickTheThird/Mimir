"""The coding procedure on TypeScript, with Node's own test runner."""

import json
import sys

from mimir.agent.procedure import (
    add_missing_imports,
    apply_symbol_changes,
    locate,
    probe_ts,
    remove_definition,
    rename_everywhere,
    run_suite,
    symbol_targets,
)
from mimir.eval.tasks import TS, build_project, grade, load_tasks
from mimir.llm.base import ChatResponse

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


def test_a_called_function_exported_elsewhere_is_imported_by_code(tmp_path):
    task = TASKS["ts-fix-total"]
    root = project(task.id, tmp_path)
    target = root / "src/cart.ts"
    target.write_text(
        target.read_text().replace(
            "    return this.lines.reduce((sum, l) => sum + l.unitMinor, 0);",
            "    return applyCode("
            'this.lines.reduce((sum, l) => sum + l.unitMinor * l.qty, 0), "x");',
        )
    )
    assert add_missing_imports(root, ["src/cart.ts"]) == [
        'src/cart.ts: import { applyCode } from "./discount.ts";'
    ]
    assert target.read_text().startswith('import { applyCode } from "./discount.ts";\n')
    assert add_missing_imports(root, ["src/cart.ts"]) == []


class Probe:
    def __init__(self, test):
        self.test = test

    async def chat(self, messages, options=None, **kwargs):
        return ChatResponse(content=json.dumps({"test": self.test}))


PROBE = """import { test } from "node:test";
import assert from "node:assert/strict";
import { Cart } from "../src/cart.ts";

test("total multiplies", () => {
  const cart = new Cart();
  cart.add({ sku: "A", unitMinor: 250, qty: 2 });
  assert.equal(cart.total(), 500);
});
"""


async def test_a_typescript_probe_runs_once_and_leaves_nothing(tmp_path):
    task = TASKS["ts-cart-already"]
    root = project(task.id, tmp_path)
    located = locate(root, task.instruction, run_suite(root, task.test_command, PYTHON))
    assert await probe_ts(Probe(PROBE), root, task.instruction, located, PYTHON) is True
    broken = PROBE.replace("500", "501")
    assert await probe_ts(Probe(broken), root, task.instruction, located, PYTHON) is False
    assert not list(root.glob("test/mimir_probe*"))
