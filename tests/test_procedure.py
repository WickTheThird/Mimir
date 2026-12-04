"""The coding procedure: every step that is code is checked here without a model."""

import json
import sys
from pathlib import Path

import pytest

from mimir.agent.procedure import (
    add_missing_imports,
    apply_model_edits,
    apply_symbol_changes,
    changed_paths,
    clean_path,
    drop_duplicates,
    example_test,
    expectation_gaps,
    failure_excerpt,
    identifiers,
    keep_unchanged_definitions,
    locate,
    named_definitions,
    probe_test,
    remove_definition,
    rename_everywhere,
    run_procedure,
    run_suite,
    set_state,
    symbol_targets,
    untouched,
    with_extra_test,
    working_state,
    written_as_code,
)
from mimir.decide import Verdict
from mimir.eval.tasks import HELDOUT, HELDOUT2, build_project, grade, load_tasks
from mimir.llm.base import ChatResponse
from mimir.tools.code import scrubbed_env

TASKS = {t.id: t for t in load_tasks()}
PYTHON = sys.executable


class ScriptedRouter:
    """Replies with prepared edits per format, in order, and records every prompt."""

    def __init__(self, *edits, changes=()):
        self.queues = {"edits": list(edits), "changes": list(changes)}
        self.prompts = []

    async def chat(self, messages, options=None, **kwargs):
        key = options.response_format["json_schema"]["name"]
        self.prompts.append((key, messages[-1].content))
        queue = self.queues.setdefault(key, [])
        return ChatResponse(content=json.dumps(queue.pop(0) if queue else {key: []}))


def project(task_id, tmp_path):
    return build_project(TASKS[task_id], tmp_path)


def edit(path, find, replace):
    return {"path": path, "find": find, "replace": replace}


def wrong_symbol():
    return {
        "changes": [
            {
                "target": "invoicing/tax.py::vat_for",
                "code": "def vat_for(net_minor, rate_percent):\n    return 0\n",
            }
        ]
    }


@pytest.mark.parametrize(
    ("task_id", "first"),
    [
        ("fix-render-padding", "invoicing/money.py"),
        ("fix-store-missing-traceback", "invoicing/store.py"),
        ("feature-terms-14", "invoicing/config.py"),
        ("fix-numbering-year-reset", "invoicing/numbering.py"),
        ("feature-due-skips-weekend", "invoicing/due.py"),
        ("feature-reject-unknown-settings", "invoicing/config.py"),
        ("fix-vat-already-right", "invoicing/tax.py"),
    ],
)
def test_locate_puts_the_right_file_in_front(task_id, first, tmp_path):
    root = project(task_id, tmp_path)
    baseline = run_suite(root, TASKS[task_id].test_command, PYTHON)
    located = locate(root, TASKS[task_id].instruction, baseline)
    assert first in located.editable[:2], located.reasons


def test_locate_never_offers_a_test_file_as_editable(tmp_path):
    root = project("fix-vat-truncates", tmp_path)
    baseline = run_suite(root, TASKS["fix-vat-truncates"].test_command, PYTHON)
    located = locate(root, TASKS["fix-vat-truncates"].instruction, baseline)
    assert "invoicing/tax.py" in located.editable
    assert not any(p.startswith("tests/") for p in located.editable)
    assert any("test_vat_rounds_half_up" in k for k in located.spec)


def test_a_name_the_task_introduces_is_reported_as_new(tmp_path):
    root = project("feature-credit-note-numbers", tmp_path)
    located = locate(
        root,
        TASKS["feature-credit-note-numbers"].instruction,
        run_suite(root, "python -m pytest -q -p no:cacheprovider", PYTHON),
    )
    assert located.new_names == ["next_credit_note_number"]


def test_identifiers_skip_builtins_and_keep_short_snake_case():
    found = identifiers("to_minor('12.5') raises KeyError; call `due_date` and LineItem")
    assert found == ["to_minor", "due_date", "LineItem"]


def test_rename_is_done_by_code_and_passes_the_hidden_tests(tmp_path):
    root = project("refactor-rename-format", tmp_path)
    changed = rename_everywhere(root, "format_minor", "format_money")
    assert set(changed) == {"invoicing/money.py", "invoicing/render.py", "tests/test_money.py"}
    assert grade(TASKS["refactor-rename-format"], root)[0] == []


def test_removal_is_done_by_code_with_its_test_and_import(tmp_path):
    root = project("refactor-remove-legacy", tmp_path)
    changed, problem = remove_definition(root, "legacy_render", with_tests=True)
    assert problem == ""
    assert set(changed) == {"invoicing/render.py", "tests/test_render.py"}
    assert grade(TASKS["refactor-remove-legacy"], root)[0] == []


def test_removal_refuses_to_leave_a_dangling_caller(tmp_path):
    root = project("refactor-remove-legacy", tmp_path)
    _, problem = remove_definition(root, "subtotal", with_tests=False)
    assert "still used" in problem


def test_edits_to_a_failing_test_the_task_points_at_are_refused(tmp_path):
    root = project("fix-vat-truncates", tmp_path)
    changed, problems = apply_model_edits(
        root,
        [edit("tests/test_tax.py", "== 135", "== 134")],
        ["invoicing/tax.py"],
        protected={"tests/test_tax.py"},
    )
    assert changed == []
    assert "failing test" in problems[0]


def test_an_edit_matches_despite_wrong_indentation(tmp_path):
    root = project("fix-vat-truncates", tmp_path)
    changed, problems = apply_model_edits(
        root,
        [
            edit(
                "invoicing/tax.py",
                "return int(exact)",
                "return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP))",
            )
        ],
        ["invoicing/tax.py"],
        protected=set(),
    )
    assert (changed, problems) == (["invoicing/tax.py"], [])
    assert "    return int(exact.quantize" in (root / "invoicing/tax.py").read_text()


def test_a_new_file_needs_an_empty_find_and_a_missing_find_is_reported(tmp_path):
    root = project("fix-vat-truncates", tmp_path)
    changed, problems = apply_model_edits(
        root,
        [edit("invoicing/extra.py", "", "X = 1\n"), edit("invoicing/tax.py", "no such line", "y")],
        ["invoicing/tax.py"],
        protected=set(),
    )
    assert changed == ["invoicing/extra.py"]
    assert "matched 0 times" in problems[0]


def test_state_round_trips_including_created_files(tmp_path):
    root = project("fix-vat-truncates", tmp_path)
    clean = working_state(root)
    (root / "invoicing/extra.py").write_text("X = 1\n")
    (root / "invoicing/tax.py").write_text("broken\n")
    assert set(changed_paths(root)) == {"invoicing/extra.py", "invoicing/tax.py"}
    set_state(root, clean)
    assert changed_paths(root) == []
    assert not (root / "invoicing/extra.py").exists()


def test_failure_excerpt_keeps_the_assertion():
    output = (
        "....F\n___ test_x ___\n\n    def test_x():\n>       assert 1 == 2\n"
        "E       assert 1 == 2\n\ntests/test_a.py:3: AssertionError\n"
        "FAILED tests/test_a.py::test_x\n"
    )
    excerpt = failure_excerpt(output)
    assert "E       assert 1 == 2" in excerpt
    assert "tests/test_a.py:3: AssertionError" in excerpt


async def test_the_procedure_keeps_the_best_candidate_and_repairs_from_it(tmp_path):
    root = project("fix-vat-truncates", tmp_path)
    close = {
        "edits": [
            edit(
                "invoicing/tax.py",
                "return int(exact)",
                "return exact.quantize(Decimal(1), rounding=ROUND_HALF_UP)",
            )
        ]
    }
    right = {
        "edits": [
            edit(
                "invoicing/tax.py",
                "return exact.quantize(Decimal(1), rounding=ROUND_HALF_UP)",
                "return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP))",
            )
        ]
    }
    router = ScriptedRouter(close, right, changes=[wrong_symbol(), wrong_symbol()])
    report = await run_procedure(
        router,
        root,
        TASKS["fix-vat-truncates"].instruction,
        test_command=TASKS["fix-vat-truncates"].test_command,
    )
    assert report.outcome == "done", report.stages
    assert report.rounds == 2
    round_two = [text for key, text in router.prompts if key == "edits"][1]
    assert "return exact.quantize" in round_two
    assert grade(TASKS["fix-vat-truncates"], root)[0] == []


async def test_the_procedure_undoes_everything_when_nothing_improves(tmp_path):
    root = project("feature-due-skips-weekend", tmp_path)
    router = ScriptedRouter(*[{"edits": [edit("invoicing/due.py", "nothing like this", "x")]}] * 9)
    report = await run_procedure(
        router,
        root,
        TASKS["feature-due-skips-weekend"].instruction,
        test_command=TASKS["feature-due-skips-weekend"].test_command,
    )
    assert report.outcome == "blocked"
    assert changed_paths(root) == []


async def test_a_rename_never_calls_the_model(tmp_path):
    root = project("refactor-rename-format", tmp_path)
    router = ScriptedRouter()
    report = await run_procedure(
        router,
        root,
        TASKS["refactor-rename-format"].instruction,
        test_command=TASKS["refactor-rename-format"].test_command,
    )
    assert (report.outcome, report.method, router.prompts) == ("done", "rename", [])


def test_a_symbol_change_replaces_a_method_inside_its_class(tmp_path):
    root = project("feature-quantity-positive", tmp_path)
    changed, problems = apply_symbol_changes(
        root,
        [
            {
                "target": "invoicing/models.py::LineItem.amount_minor",
                "code": "@property\ndef amount_minor(self) -> int:\n    return 0\n",
            },
            {"target": "invoicing/models.py::<end>", "code": "LIMIT = 3"},
        ],
    )
    text = (root / "invoicing/models.py").read_text()
    assert (changed, problems) == (["invoicing/models.py"], [])
    assert "    @property\n    def amount_minor(self) -> int:\n        return 0\n" in text
    assert text.endswith("\n\n\nLIMIT = 3\n")


def test_symbol_targets_name_methods_constants_and_imports(tmp_path):
    root = project("feature-quantity-positive", tmp_path)
    targets = symbol_targets(root, ["invoicing/models.py", "invoicing/config.py"])
    assert "invoicing/models.py::LineItem.amount_minor" in targets
    assert "invoicing/models.py::<imports>" in targets
    assert "invoicing/config.py::PAYMENT_TERMS_DAYS" in targets
    assert "invoicing/config.py::<end>" in targets


def test_a_path_written_with_a_leading_slash_is_the_repository_path(tmp_path):
    root = project("feature-quantity-positive", tmp_path)
    assert clean_path(root, "/invoicing/models.py") == "invoicing/models.py"
    assert clean_path(root, f"{root.resolve()}/invoicing/models.py") == "invoicing/models.py"


def test_expectation_gaps_state_what_was_returned_and_what_was_expected():
    output = (
        "E       assert 125 == 1250\n"
        "E        +  where 125 = to_minor('12.5')\n"
        "E       AssertionError: assert 'Bricks x3  €37.50' in "
        "'Invoice\\n  Bricks x3  €37.5\\nTotal'\n"
    )
    assert expectation_gaps(output) == [
        "`to_minor('12.5')` returned 125, the test expects 1250",
        "expected the output to contain 'Bricks x3  €37.50'; "
        "the closest line is '  Bricks x3  €37.5'",
    ]


def test_test_processes_get_a_home_outside_the_worktree(tmp_path):
    root = project("fix-vat-truncates", tmp_path)
    env = scrubbed_env(root)
    assert Path(env["HOME"]).parent == root.resolve().parent
    assert root.resolve() not in Path(env["HOME"]).parents


async def test_an_old_assertion_of_the_changed_behaviour_is_updated_by_code(tmp_path):
    task = TASKS["feature-terms-14"]
    root = project("feature-terms-14", tmp_path)
    change = {
        "edits": [edit("invoicing/config.py", "PAYMENT_TERMS_DAYS = 30", "PAYMENT_TERMS_DAYS = 14")]
    }
    report = await run_procedure(
        ScriptedRouter(change), root, task.instruction, test_command=task.test_command
    )
    assert report.outcome == "done", report.stages
    assert '"Due: 2026-03-16"' in (root / "tests/test_render.py").read_text()
    assert grade(task, root)[0] == []


async def test_a_failing_test_the_task_points_at_is_never_rewritten_to_pass(tmp_path):
    task = TASKS["fix-vat-truncates"]
    root = project("fix-vat-truncates", tmp_path)
    wrong = {"edits": [edit("invoicing/tax.py", "return int(exact)", "return int(exact) + 0")]}
    report = await run_procedure(
        ScriptedRouter(*[wrong] * 9), root, task.instruction, test_command=task.test_command
    )
    assert report.outcome == "blocked"
    assert "tests/test_tax.py" not in changed_paths(root)


def test_a_cosmetic_rewrite_is_undone_and_a_real_change_kept():
    original = 'X = "a"\n\n\ndef f():\n    return "x"\n\n\ndef g():\n    return 1\n'
    noise = (
        "# a comment\nX = 'a'\n\n\ndef f():\n    return 'x'  # same\n\n\ndef g():\n    return 1\n"
    )
    assert keep_unchanged_definitions(original, noise) == original
    real = "X = 'a'\n\n\ndef f():\n    return 'x'\n\n\ndef g():\n    return 2\n"
    merged = keep_unchanged_definitions(original, real)
    assert 'X = "a"' in merged and 'return "x"' in merged and "return 2" in merged


def test_a_bug_report_example_becomes_a_test(tmp_path):
    root = project("fix-parse-short-fraction", tmp_path)
    path = example_test(root, TASKS["fix-parse-short-fraction"].instruction)
    assert path is not None and root.resolve() not in path.parents
    text = path.read_text()
    assert "from invoicing.money import to_minor" in text
    assert "assert to_minor('12.5') == 1250" in text


def test_a_named_function_left_as_it_was_is_reported(tmp_path):
    root = project("feature-vat-line", tmp_path)
    named = named_definitions(root, TASKS["feature-vat-line"].instruction)
    assert ("invoicing/render.py", "render_text") in named
    assert "render_text" in untouched(root, named)
    target = root / "invoicing/render.py"
    target.write_text(target.read_text().replace('f"Invoice {', 'f"INVOICE {'))
    assert "render_text" not in untouched(root, named)


def test_an_extra_test_file_still_collects_the_project_tests():
    extra = Path("/tmp/x/test_examples.py")
    assert with_extra_test("python -m pytest -q -p no:cacheprovider", extra) == (
        "python -m pytest -q -p no:cacheprovider . /tmp/x/test_examples.py"
    )
    assert (
        with_extra_test("pytest -q tests/unit", extra)
        == "pytest -q tests/unit /tmp/x/test_examples.py"
    )


class ProbeRouter:
    def __init__(self, test):
        self.test = test

    async def chat(self, messages, options=None, **kwargs):
        return ChatResponse(content=json.dumps({"test": self.test}))


async def test_a_probe_that_passes_on_untouched_code_means_already_done(tmp_path):
    root = project("fix-store-missing-already", tmp_path)
    located = locate(
        root,
        TASKS["fix-store-missing-already"].instruction,
        run_suite(root, "python -m pytest -q", PYTHON),
    )
    probe = (
        "import pytest\nfrom invoicing.store import InvoiceStore\n\n\ndef test_task():\n"
        "    with pytest.raises(LookupError):\n        InvoiceStore().get('x')\n"
    )
    assert await probe_test(ProbeRouter(probe), root, "t", located, PYTHON) is True


async def test_a_probe_that_fails_means_a_change_is_needed_and_a_broken_one_means_unknown(tmp_path):
    root = project("fix-store-missing-traceback", tmp_path)
    located = locate(
        root,
        TASKS["fix-store-missing-traceback"].instruction,
        run_suite(root, "python -m pytest -q", PYTHON),
    )
    probe = (
        "import pytest\nfrom invoicing.store import InvoiceStore\n\n\ndef test_task():\n"
        "    with pytest.raises(LookupError):\n        InvoiceStore().get('x')\n"
    )
    assert await probe_test(ProbeRouter(probe), root, "t", located, PYTHON) is True
    wrong = probe.replace("LookupError", "PermissionError")
    assert await probe_test(ProbeRouter(wrong), root, "t", located, PYTHON) is None
    asserting = (
        "from invoicing.store import InvoiceStore\n\n\ndef test_task():\n"
        "    assert InvoiceStore().numbers() == ['x']\n"
    )
    assert await probe_test(ProbeRouter(asserting), root, "t", located, PYTHON) is False


class SequenceRouter:
    def __init__(self, tests):
        self.tests = list(tests)
        self.prompts = []

    async def chat(self, messages, options=None, **kwargs):
        self.prompts.append(messages[-1].content)
        return ChatResponse(content=json.dumps({"test": self.tests.pop(0)}))


async def test_a_probe_that_crashes_on_bad_values_gets_one_retry_with_the_crash(tmp_path):
    task = {t.id: t for t in load_tasks(HELDOUT2)}["h2-feature-alerts-sorted"]
    root = build_project(task, tmp_path)
    located = locate(root, task.instruction, run_suite(root, task.test_command, PYTHON))
    probe = (
        "from stock.alerts import alert_lines\nfrom stock.items import Item\n"
        "from stock.warehouse import Warehouse\n\n\ndef test_task():\n"
        "    warehouse = Warehouse()\n"
        "    warehouse.add(Item('{a}', 'Widget', 4, 5))\n"
        "    warehouse.add(Item('{b}', 'Bolt', 1, 10))\n"
        "    assert [line.split()[1] for line in alert_lines(warehouse)] == ['{b}', '{a}']\n"
    )
    crashing = probe.format(a="A", b="B")
    valid = probe.format(a="ABC-1234", b="XYZ-0001")
    router = SequenceRouter([crashing, valid])
    assert await probe_test(router, root, task.instruction, located, PYTHON) is False
    assert len(router.prompts) == 2 and "not a SKU" in router.prompts[1]
    assert "--- stock/sku.py" in router.prompts[1] and "_SKU" in router.prompts[1]
    wrong_constructor = valid.replace("Warehouse()", "Warehouse(items=[])")
    imports = SequenceRouter([wrong_constructor, valid])
    assert await probe_test(imports, root, task.instruction, located, PYTHON) is False
    assert "--- stock/warehouse.py" in imports.prompts[1]
    stubborn = SequenceRouter([crashing, crashing])
    assert await probe_test(stubborn, root, task.instruction, located, PYTHON) is None
    assert len(stubborn.prompts) == 2


HELD = {t.id: t for t in load_tasks(HELDOUT)}


def test_a_file_named_like_a_task_word_is_located(tmp_path):
    task = HELD["ho-fix-report-plural"]
    root = build_project(task, tmp_path)
    located = locate(root, task.instruction, run_suite(root, task.test_command, PYTHON))
    assert "booking/report.py" in located.editable[:2], located.reasons


def test_a_name_used_but_not_imported_is_imported_from_its_module(tmp_path):
    task = HELD["ho-feature-min-booking"]
    root = build_project(task, tmp_path)
    target = root / "booking/calendar.py"
    target.write_text(
        target.read_text().replace(
            '            raise ValueError("a booking must end after it starts")\n',
            '            raise ValueError("a booking must end after it starts")\n'
            "        if booking.minutes < MIN_BOOKING_MINUTES:\n"
            '            raise ValueError("too short")\n',
        )
    )
    added = add_missing_imports(root, ["booking/calendar.py"])
    assert added == ["booking/calendar.py: from booking.config import MIN_BOOKING_MINUTES"]
    assert run_suite(root, task.test_command, PYTHON).passed


async def test_a_probe_that_ignores_the_values_the_task_gives_does_not_count(tmp_path):
    task = HELD["ho-feature-report-hours"]
    root = build_project(task, tmp_path)
    located = locate(root, task.instruction, run_suite(root, task.test_command, PYTHON))
    vague = (
        "from booking.times import format_time\n\n\ndef test_task():\n"
        "    assert format_time(570) == '09:30'\n"
    )
    assert await probe_test(ProbeRouter(vague), root, task.instruction, located, PYTHON) is None


def test_a_definition_pasted_twice_is_removed_and_a_different_one_reported(tmp_path):
    task = TASKS["fix-vat-truncates"]
    root = build_project(task, tmp_path)
    target = root / "invoicing/tax.py"
    original = target.read_text()
    target.write_text(original + "\n\n" + original.split("\n\n\n", 1)[1])
    assert drop_duplicates(root, ["invoicing/tax.py"]) == []
    assert target.read_text().count("def vat_for") == 1
    target.write_text(original + "\n\ndef vat_for(net_minor, rate_percent):\n    return 0\n")
    assert drop_duplicates(root, ["invoicing/tax.py"]) == [
        "invoicing/tax.py defines vat_for twice, differently; keep one"
    ]


async def test_a_failing_probe_vetoes_an_already_done_verdict(tmp_path):
    class SaysDone:
        available = True

        async def decide_async(self, context, fields, session_id=""):
            return {"state": Verdict("state", "already_done", 1.0, {"already_done": 1.0})}

    task = TASKS["fix-store-missing-traceback"]
    root = project("fix-store-missing-traceback", tmp_path)
    failing = (
        "from invoicing.store import InvoiceStore\n\n\ndef test_task():\n"
        "    assert InvoiceStore().numbers() == ['INV-2026-099']\n"
    )
    router = ScriptedRouter()
    router.queues["test"] = [{"test": failing}]
    report = await run_procedure(
        router,
        root,
        task.instruction,
        test_command=task.test_command,
        decider=SaysDone(),
        max_rounds=1,
    )
    assert report.outcome != "already_done"


async def test_a_probe_that_disagrees_with_every_edit_attempt_is_written_once_more(tmp_path):
    task = TASKS["fix-vat-already-right"]
    probe = (
        "from invoicing.tax import vat_for\n\n\ndef test_task():\n"
        "    assert vat_for(101, 20) == {}\n"
    )
    router = ScriptedRouter()
    router.queues["test"] = [{"test": probe.format(21)}, {"test": probe.format(20)}]
    report = await run_procedure(
        router, project(task.id, tmp_path), task.instruction, test_command=task.test_command
    )
    assert report.outcome == "already_done"
    reprobe = [prompt for key, prompt in router.prompts if key == "test"][-1]
    assert "found nothing to change" in reprobe
    stubborn = ScriptedRouter()
    stubborn.queues["test"] = [{"test": probe.format(21)}, {"test": probe.format(21)}]
    report = await run_procedure(
        stubborn,
        project(task.id, tmp_path / "again"),
        task.instruction,
        test_command=task.test_command,
        max_rounds=1,
    )
    assert report.outcome != "already_done"


def test_quoted_values_are_not_names_the_task_introduces():
    text = "Bug report: slugify('Hello_World') returns 'hello_world' but it should be \"a_b\"."
    assert identifiers(text) == ["slugify"]


def test_only_names_written_as_code_count_as_new():
    assert written_as_code("Add NextCreditNote(year) to numbering", "NextCreditNote")
    assert written_as_code("Introduce DEFAULT_LIMIT set to 2", "DEFAULT_LIMIT")
    assert written_as_code("Add `totalVat` to totals", "totalVat")
    assert not written_as_code("Support iPhone users in the cart", "iPhone")


def test_route_placeholders_are_not_names_to_define():
    text = "Export balancePath(accountId) that returns /v1/accounts/{account_id}/balance."
    assert identifiers(text) == ["balancePath", "accountId"]


def test_possessives_are_not_quotes():
    text = "Reuse mimir's existing RateLimiter class for the MCP server's investigate tool."
    assert "RateLimiter" in identifiers(text)
