"""The feature builder: plans checked against the code, steps that must touch their file."""

import subprocess

from mimir.agent.procedure import defines
from mimir.build.plan import Step, validate
from mimir.build.run import (
    _static,
    contract_check,
    prepare_new_file,
    step_context,
    step_prompt,
    touched,
)
from mimir.eval.investigations import build_repos
from mimir.investigate.repos import describe


def repos(tmp_path, *names):
    known = build_repos(list(names), tmp_path)
    return {n: describe(n, known[n]) for n in names}, known


def test_a_plan_keeps_real_files_and_names_and_drops_the_rest(tmp_path):
    found, _ = repos(tmp_path, "invoicing")
    plan = validate(
        [
            {
                "repo": "invoicing",
                "path": "invoicing/money.py",
                "target": "format_minor",
                "instruction": "use the symbol map",
                "depends_on": [],
            },
            {
                "repo": "invoicing",
                "path": "invoicing/money.py",
                "target": "money symbols",
                "instruction": "describe it",
                "depends_on": [1],
            },
            {
                "repo": "invoicing",
                "path": "invoicing/credit.py",
                "target": "x",
                "instruction": "a new module",
                "depends_on": [2],
            },
            {
                "repo": "invoicing",
                "path": "nowhere/deep/thing.py",
                "target": "",
                "instruction": "lost",
                "depends_on": [],
            },
            {
                "repo": "elsewhere",
                "path": "a.py",
                "target": "",
                "instruction": "x",
                "depends_on": [],
            },
        ],
        found,
    )
    assert [(s.path, s.target, s.depends_on) for s in plan.steps] == [
        ("invoicing/money.py", "format_minor", []),
        ("invoicing/money.py", "", [1]),
        ("invoicing/credit.py", "", [2]),
    ]
    assert len(plan.problems) == 3


def test_a_new_file_exists_before_its_step_and_go_gets_its_package(tmp_path):
    _, known = repos(tmp_path, "ledger", "shop")
    assert prepare_new_file(known["ledger"], "store/void.go")
    assert (known["ledger"] / "store/void.go").read_text() == "package store\n"
    assert prepare_new_file(known["shop"], "src/api.ts")
    assert (known["shop"] / "src/api.ts").read_text() == ""
    assert not prepare_new_file(known["shop"], "src/cart.ts")
    assert "src/api.ts" in touched(known["shop"])


def test_the_step_text_is_the_step_and_the_feature_is_context(tmp_path):
    _, known = repos(tmp_path, "shop")
    step = Step(2, "shop", "src/api.ts", "", "export balancePath(accountId)")
    assert step_prompt(step, known["shop"]).endswith("Create the new file src/api.ts for this.")
    existing = Step(1, "shop", "src/cart.ts", "Cart", "add applyCoupon")
    assert step_prompt(existing, known["shop"]).endswith("This changes `Cart` in src/cart.ts.")
    assert "larger feature: coupons" in step_context(existing, "coupons", [])


def test_routes_match_code_that_builds_them_from_pieces(tmp_path):
    assert _static("/v1/accounts/{account_id}/balance") == ["/v1/accounts/", "/balance"]
    found, known = repos(tmp_path, "shop")
    (known["shop"] / "src/api.ts").write_text(
        "export const balancePath = (id: number) => `/v1/accounts/${id}/balance`;\n"
    )
    subprocess.run(["git", "-C", str(known["shop"]), "add", "."], check=True)

    class Outcome:
        name = "shop"

        class worktree:
            root = known["shop"]

    plan = validate(
        [
            {
                "repo": "shop",
                "path": "src/api.ts",
                "target": "",
                "instruction": "path /v1/accounts/{account_id}/balance",
                "depends_on": [],
            }
        ],
        found,
    )
    assert contract_check("GET /v1/accounts/{account_id}/balance", [Outcome], plan) == []
    plan.steps[0].instruction = "path /v1/accounts/{account_id}/statement"
    assert contract_check("GET /v1/accounts/{account_id}/statement", [Outcome], plan)


def test_methods_without_a_keyword_are_definitions():
    assert defines("  applyCoupon(code: string): void {", "applyCoupon")
    assert defines("  public int size() {", "size")
    assert defines("  async fetchAll(ids: string[]): Promise<Item[]> {", "fetchAll")
    assert not defines("    if (existing) {", "existing")
    assert not defines("  for (const x of y) {", "for")
