"""The investigation core: checks run by code at a ref, claims with sources, a computed report."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from mimir.api.assistant import respond
from mimir.eval.investigations import build_repos, load, run_case
from mimir.investigate.checks import CheckSpec, run_check, table_indexes
from mimir.investigate.claims import Claim, Investigation, Source
from mimir.investigate.gitread import grep, resolve
from mimir.investigate.plan import rule_checks, valid_subject
from mimir.investigate.repos import describe, moved_target
from mimir.investigate.run import grounded, investigate
from mimir.llm.base import ChatResponse, LLMMessage
from mimir.tools.repo import get_repository_directory, reset_repository_directory

NAMES, CASES = load()


@pytest.fixture(scope="module")
def known(tmp_path_factory):
    return build_repos(NAMES, tmp_path_factory.mktemp("repos"))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
async def test_every_benchmark_case_is_established_by_code_alone(case, known):
    result = await run_case(case, known)
    assert result["passed"], (result["failures"], result["claims"])


async def test_an_investigation_never_touches_the_working_tree(known):
    root = known["invoicing"]
    (root / "invoicing" / "store.py").write_text("broken on purpose\n")
    (root / "scratch.txt").write_text("local work\n")
    before = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True
    ).stdout
    result = await investigate("Make InvoiceStore.list_by_customer case-insensitive", known)
    after = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True
    ).stdout
    assert before == after
    assert (root / "invoicing" / "store.py").read_text() == "broken on purpose\n"
    found = [c for c in result.claims if c.check == "symbol" and c.verdict == "holds"]
    assert found and found[0].sources[0].path == "invoicing/store.py"
    subprocess.run(["git", "-C", str(root), "checkout", "--", "."], check=True)
    (root / "scratch.txt").unlink()


def test_a_moved_repository_is_read_where_it_moved(known):
    assert (
        moved_target("DEPRECATED: moved to [invoicing](https://x/y). Do not add code.")
        == "invoicing"
    )
    repo = describe("old-invoicing", known["old-invoicing"])
    assert repo.deprecated and repo.moved_to == "invoicing"
    assert repo.ref.ref == "origin/main"


def test_indexes_are_read_from_sql_and_alembic(known, tmp_path):
    repo = describe("accounts", known["accounts"])
    found = {tuple(cols): unique for _, cols, unique in table_indexes([repo], "payments")}
    assert found == {("account_id", "created_at"): False, ("status",): False}
    accounts = {tuple(cols) for _, cols, _ in table_indexes([repo], "accounts")}
    assert ("email",) in accounts


def test_a_partly_covering_index_is_reported_as_such(known):
    repo = describe("accounts", known["accounts"])
    claim = run_check([repo], CheckSpec("index", "payments:account_id,status"))
    assert claim.verdict == "differs"
    assert "serves `account_id`" in claim.detail


def test_a_name_with_no_definition_falls_back_to_where_the_string_appears(known):
    repo = describe("accounts", known["accounts"])
    claim = run_check([repo], CheckSpec("symbol", "list_account_payments_route_does_not_exist"))
    assert claim.verdict == "absent"
    claim = run_check([repo], CheckSpec("symbol", "payments"))
    assert claim.verdict != "absent"


def test_grep_reads_the_ref_not_the_checkout(known):
    root = known["stock"]
    ref = resolve("stock", root)
    (root / "stock" / "config.py").write_text("CASE_SIZE = 99\n")
    hits = grep(ref, "CASE_SIZE", fixed=True, word=True)
    assert any("CASE_SIZE = 12" in text for _, _, text in hits)
    subprocess.run(["git", "-C", str(root), "checkout", "--", "."], check=True)


def test_a_claim_is_proven_by_two_independent_kinds_of_source():
    one = Claim("x", "holds", "x exists", "symbol", [Source("code", "r", "s", "a.py", 1)])
    two = Claim(
        "x",
        "holds",
        "x exists",
        "literal",
        [Source("code", "r", "s", "a.py", 1), Source("contract", "r", "s", "spec.yml", 9)],
    )
    model = Claim("x", "holds", "x", "read", [Source("model", "r", "s", "a.py", 1)])
    assert (one.strength, two.strength, model.strength) == ("likely", "proven", "unverified")


def test_the_report_turns_contradictions_into_questions():
    result = Investigation(
        "q",
        [
            Claim(
                "`block_id`",
                "absent",
                "nothing defines `block_id`",
                "symbol",
                assumed=True,
                searched=["repo"],
            )
        ],
        repos=[
            {
                "name": "old",
                "ref": "origin/main",
                "sha": "abc",
                "deprecated": True,
                "moved_to": "new",
            }
        ],
    )
    text = result.markdown()
    assert "**Contradicts the request**" in text
    assert "The request assumes `block_id`, and the code has none" in text
    assert "old says it moved to new" in text


def test_a_reader_fact_counts_only_when_its_names_are_on_its_line():
    lines = ["def get(self, number):", "    return self._by_number[number]"]
    assert grounded("`get` returns `_by_number` entries", lines, 2, 1)
    assert not grounded("`fetch_all` is called here", lines, 2, 1)
    assert not grounded("`get` exists", lines, 9, 1)


def test_rules_find_routes_params_tables_and_assumptions():
    specs = rule_checks(
        "Reuse the existing filter[to] parameter on GET /v2/messaging_optouts, and index the "
        "number_blocks table (receiving_num, only_profile_id).",
        [],
    )
    found = {(s.type, s.subject, s.assumed) for s in specs}
    assert ("literal", "filter[to]", True) in found
    assert ("literal", "/v2/messaging_optouts", True) in found
    assert ("index", "number_blocks:receiving_num,only_profile_id", True) in found


def test_planned_subjects_must_look_like_what_their_check_reads():
    assert valid_subject("symbol", "list_by_customer") and not valid_subject("symbol", "pagination")
    assert valid_subject("field", "Store.Limit") and not valid_subject("field", "number_blocks.id")
    assert valid_subject("index", "payments:account_id,status")


def test_repos_fixture_has_an_origin_main(known):
    assert Path(known["shop"] / ".git").exists()
    assert resolve("shop", known["shop"]).ref == "origin/main"


class Quiet:
    async def chat(self, messages, options=None, **kwargs):
        schema = (
            (options.response_format or {}).get("json_schema", {}).get("name") if options else None
        )
        content = (
            json.dumps({schema: []}) if schema else "The store exists; the lookup table does not."
        )
        return ChatResponse(content=content)


async def test_a_ticket_through_v1_is_answered_with_the_computed_report(settings, known):
    reset_repository_directory()
    directory = get_repository_directory(settings)
    for name, root in known.items():
        directory.register_session(name, root, "benchmark project")
    runner = SimpleNamespace(settings=settings, router=Quiet(), registry=None)
    question = (
        "INV-101: make InvoiceStore.list_by_customer case-insensitive, reusing the existing "
        "customer_index lookup table."
    )
    parts = [p async for p in respond([LLMMessage.user(question)], runner, settings)]
    reset_repository_directory()
    assert parts[0].text.startswith("Understood as: investigate")
    assert any(p.text.startswith("Ran ") for p in parts if p.kind == "progress")
    answer = parts[-1].text
    assert "**Contradicts the request**" in answer and "customer_index" in answer
    assert "invoicing/store.py" in answer
