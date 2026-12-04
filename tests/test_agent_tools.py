"""MIMIR's tools for a coding agent: recall past findings, read real docs, run the repo's checks."""

import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from mimir.explore.docs import is_official, official_hosts, read_docs, search_queries
from mimir.knowledge.recall import markdown, recall, terms
from mimir.mcp.agent import bound_repo, clip, map_flow_text, with_repo
from mimir.mcp.server import build_server
from mimir.tools.checks import (
    Check,
    Checks,
    changed_files,
    compose_database,
    database_env,
    deadcode,
    go_env,
    linters,
    make_target,
    run_checks,
)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def session_line(kind: str, text: str, when: str = "2026-11-18T10:00:00Z") -> str:
    return json.dumps(
        {"type": kind, "timestamp": when, "message": {"content": [{"type": "text", "text": text}]}}
    )


def test_terms_keep_identifiers_whole_and_stem_words():
    assert terms("the self_certify_whatsapp_business endpoint for verification") == [
        "self_certify_whatsapp_business",
        "endpoi",
        "verifi",
    ]


def test_recall_finds_a_memory_note_and_a_session_message(tmp_path):
    write(
        tmp_path / ".claude/projects/-Users-x-Documents-wa/memory/open-items.md",
        "# Open items\n\nPartner-led verification: POST /123/self_certify_whatsapp_business, "
        "only for Select partners.\n\n# Other\n\nnothing here",
    )
    session = tmp_path / ".claude/projects/-Users-x-Documents-wa/abc.jsonl"
    write(
        session,
        "\n".join(
            [
                session_line("user", "how do we verify the business for them?"),
                session_line(
                    "assistant",
                    "Found it: self_certify_whatsapp_business takes multipart documents.",
                ),
                json.dumps(
                    {
                        "type": "user",
                        "message": {
                            "content": [
                                {
                                    "type": "tool_result",
                                    "content": "self_certify_whatsapp_business secret dump",
                                }
                            ]
                        },
                    }
                ),
            ]
        ),
    )
    found = recall("self_certify_whatsapp_business verification", home=tmp_path)
    assert [m.source for m in found] == ["memory", "session"]
    assert "only for Select partners" in found[0].text
    assert found[1].when == "2026-11-18" and "multipart" in found[1].text
    assert all("secret dump" not in m.text for m in found)
    assert "What you already found" in markdown("q", found)
    assert "Nothing in your memory" in markdown("q", [])


def test_a_long_message_does_not_win_on_length(tmp_path):
    noise = "partner business verification " * 3 + "x " * 2000 + "self certify"
    write(
        tmp_path / ".claude/projects/p/memory/a.md",
        "# Note\n\nself certify partner business verification endpoint is POST /self_certify",
    )
    write(tmp_path / ".claude/projects/p/s.jsonl", session_line("assistant", noise))
    found = recall("self certify partner business verification endpoint", home=tmp_path)
    assert found[0].source == "memory"


def test_official_pages_come_first_and_identifiers_become_words():
    hosts = official_hosts("Meta WhatsApp partner-led verification")
    assert "developers.facebook.com" in hosts
    assert is_official("https://developers.facebook.com/docs/x", hosts)
    assert is_official("https://docs.example.com/x", ())
    assert not is_official("https://medium.com/x", hosts)
    queries = search_queries("Meta self_certify_whatsapp_business API", hosts)
    assert "Meta self certify whatsapp business API" in queries
    assert queries[-1].startswith("site:developers.facebook.com ")


class Tools:
    def __init__(self, results, pages):
        self.results, self.pages, self.calls = results, pages, []

    async def __call__(self, name, args):
        self.calls.append((name, args))
        if name == "web_search":
            return SimpleNamespace(ok=bool(self.results), data={"results": self.results}, error="")
        status, content = self.pages.get(args["url"], (404, ""))
        return SimpleNamespace(
            ok=True, data={"status": status, "content": content, "title": "T"}, error=""
        )


def test_docs_read_official_pages_first_and_say_when_a_page_fails():
    tools = Tools(
        [
            {"url": "https://medium.com/guess", "title": "blog"},
            {"url": "https://developers.facebook.com/docs/gone", "title": "old"},
            {"url": "https://developers.facebook.com/docs/real", "title": "real"},
        ],
        {
            "https://developers.facebook.com/docs/real": (
                200,
                "POST /self_certify_whatsapp_business",
            )
        },
    )
    docs = asyncio.run(read_docs("Meta whatsapp verification", tools, pages=2))
    assert [p.url for p in docs.pages] == [
        "https://developers.facebook.com/docs/gone",
        "https://developers.facebook.com/docs/real",
    ]
    text = docs.markdown()
    assert "could not be read (HTTP 404)" in text and "POST /self_certify_whatsapp_business" in text
    assert "medium.com/guess" in text
    empty = asyncio.run(read_docs("Meta whatsapp verification", Tools([], {})))
    assert "returned nothing" in empty.markdown() and not empty.pages


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True)


def test_checks_run_the_repos_own_tests_and_report_only_failures(tmp_path):
    root = tmp_path / "repo"
    write(root / "pyproject.toml", "[project]\nname='r'\n")
    write(root / "tests/test_x.py", "def test_ok():\n    assert True\n")
    git(tmp_path, "init", "-q", str(root))
    git(root, "add", ".")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "r")
    assert run_checks(root).passed
    write(root / "tests/test_y.py", "def test_bad():\n    assert 1 == 2\n")
    assert changed_files(root) == ["tests/test_y.py"]
    result = run_checks(root)
    assert not result.passed and "test_bad" in result.markdown()
    write(root / "ruff.toml", "")
    assert [n for n, _ in linters(root, ["a.py", "b.go"])] in ([], ["ruff"])


def test_the_agent_profile_offers_few_tools_with_short_answers():
    async def names():
        return [t.name for t in await build_server("agent").list_tools()]

    assert asyncio.run(names()) == [
        "recall",
        "remember",
        "docs",
        "plan_ticket",
        "map_flow",
        "locate_error",
        "code_change",
        "check_repo",
        "cluster",
    ]
    cut = clip("x" * 20, 10)
    assert cut.startswith("x" * 10) and "1 to 10 of 20" in cut
    assert with_repo("fix it", "messaging-whatsapp").endswith("Repository: messaging-whatsapp")
    assert with_repo("fix messaging-whatsapp", "messaging-whatsapp") == "fix messaging-whatsapp"


def test_a_ticket_number_alone_is_refused_with_what_to_send():
    from mimir.mcp.agent import plan_ticket_impl

    text = asyncio.run(plan_ticket_impl("MSG-3106", "messaging-whatsapp"))
    assert "needs the ticket's text" in text


def test_compressed_codex_sessions_are_searched_and_digests_are_reused(tmp_path):
    import zstandard

    from mimir.knowledge.recall import digest

    line = json.dumps(
        {
            "type": "response_item",
            "timestamp": "2026-04-01T09:00:00Z",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "output_text", "text": "Lorcan is unblocked once MSG-6608 ships"}
                ],
            },
        }
    )
    session = tmp_path / ".codex/sessions/2026/04/01/rollout-1.jsonl.zst"
    session.parent.mkdir(parents=True)
    session.write_bytes(zstandard.ZstdCompressor().compress((line + "\n").encode()))
    found = recall("Lorcan unblocked MSG-6608", home=tmp_path, cache=tmp_path / "cache")
    assert found and found[0].source == "session" and found[0].where == "codex"
    assert found[0].when == "2026-04-01" and "MSG-6608" in found[0].text
    built = digest(session, tmp_path / "cache")
    before = built.stat().st_mtime_ns
    assert digest(session, tmp_path / "cache").stat().st_mtime_ns == before


def test_the_same_failure_twice_says_stop(tmp_path):
    from mimir.mcp.agent import futility
    from mimir.tools.checks import Check, Checks

    failing = Checks(tmp_path, checks=[Check("tests", "pytest", False, "test_x failed at 0.12s")])
    other = Checks(tmp_path, checks=[Check("tests", "pytest", False, "test_y failed")])
    assert futility(tmp_path, failing) == ""
    again = Checks(tmp_path, checks=[Check("tests", "pytest", False, "test_x failed at 0.31s")])
    assert futility(tmp_path, again).startswith("**Stop.**")
    assert futility(tmp_path, other) == ""


def test_overnight_keeps_only_complete_passing_attempts_and_lets_kev_break_ties():
    from mimir.build.overnight import Attempt, choose, missing_names
    from mimir.decide.base import Verdict

    assert missing_names("add MAX_RETRIES and use it in `send_batch`", "+MAX_RETRIES = 3") == [
        "send_batch"
    ]
    worktree = SimpleNamespace(root=Path("/w"), base_commit="abc", repo_root=Path("/r"))
    a = Attempt(1, worktree, "done", checks_pass=True, diff="small")
    b = Attempt(2, worktree, "done", checks_pass=True, diff="complete")
    c = Attempt(3, worktree, "done", checks_pass=True, missing=["send_batch"])
    assert a.survives and not c.survives

    class Kev:
        name = "kev"
        available = True

        def decide(self, context, fields):
            return {"best": Verdict("best", "attempt_2", 0.9)}

    picked, how = asyncio.run(choose("task", [a, b], Kev()))
    assert picked is b and "kev chose it" in how


def test_ollama_log_shows_how_much_each_prompt_reused(tmp_path):
    from mimir.monitor.agentcheck import cache_markdown, cache_turns

    log = write(
        tmp_path / "ollama.log",
        "slot operator(): id  0 | task 7 | new prompt, n_ctx_slot = 65536, n_keep = 4, "
        "task.n_tokens = 30000\n"
        "slot print_timing: id  0 | task 7 | prompt eval time =  190000.00 ms / 24000 tokens (x)\n"
        "slot operator(): id  0 | task 9 | new prompt, n_ctx_slot = 65536, n_keep = 4, "
        "task.n_tokens = 31000\n"
        "slot print_timing: id  0 | task 9 | prompt eval time =  4000.00 ms /   500 tokens (x)\n",
    )
    turns = cache_turns(log)
    assert [(t.prompt, t.read) for t in turns] == [(30000, 24000), (31000, 500)]
    assert "1/2 large prompts" in cache_markdown(turns)


def test_a_tool_call_is_graded_on_parse_and_choice():
    from mimir.monitor.agentcheck import Probe, _grade

    good = _grade(
        Probe("x", "grep", "first"),
        {"tool_calls": [{"function": {"name": "grep", "arguments": '{"pattern": "a"}'}}]},
    )
    leaked = _grade(Probe("x", "grep", "first"), {"content": '<tool_call>{"name": "grep"}'})
    broken = _grade(
        Probe("x", "grep", "first"),
        {"tool_calls": [{"function": {"name": "grep", "arguments": "{pattern"}}]},
    )
    assert good.ok and not leaked.ok and leaked.leaked and not broken.ok


def test_opencode_setup_adds_mimir_pins_every_model_local_and_keeps_the_operators_settings():
    from mimir.cli.opencode_setup import COMMANDS, DEPLOY, MODEL, PERMISSIONS, body, merged

    mine = {
        "provider": {"litellm": {"x": 1}},
        "model": "litellm/GLM",
        "permissions": [
            {"action": "bash", "resource": "rm *", "effect": "deny"},
            {"action": "skill", "resource": "*", "effect": "allow"},
        ],
    }
    out = merged(mine, "/bin/mimir", "/bin/gopls")
    assert out["provider"]["litellm"] == {"x": 1} and out["model"] == MODEL
    assert (
        MODEL.startswith("ollama/") and MODEL.split("/")[1] in out["provider"]["ollama"]["models"]
    )
    assert out["share"] == "disabled" and out["formatter"] is True
    for hidden in ("compaction", "title", "summary", "reviewer"):
        assert out["agents"][hidden]["model"] == MODEL
    reviewer = out["agents"]["reviewer"]
    assert reviewer["mode"] == "subagent" and "partial unique index" in reviewer["system"]
    assert {"action": "edit", "resource": "*", "effect": "deny"} in reviewer["permissions"]
    servers = out["mcp"]["servers"]
    assert servers["mimir"]["command"][0] == "/bin/mimir"
    assert servers["gopls"]["command"] == ["/bin/gopls", "mcp"] and servers["docs"]["disabled"]
    assert "--no-telemetry" in servers["docs"]["command"]
    assert out["permissions"][0]["action"] == "bash" and out["permissions"][1:] == PERMISSIONS
    assert (
        set(out["commands"]) == set(COMMANDS) and "$ARGUMENTS" in out["commands"]["fix"]["template"]
    )
    assert not body(DEPLOY / "skills" / "mimir-fix" / "SKILL.md").startswith("---")
    assert merged(out, "/bin/mimir", "/bin/gopls") == out
    rules = [(r["action"], r["resource"]) for r in out["permissions"]]
    assert rules.index(("webfetch", "*")) < rules.index(
        ("webfetch", "https://developers.facebook.com/*")
    )
    for skill in COMMANDS.values():
        assert len((DEPLOY / "skills" / skill / "SKILL.md").read_text()) < 2500


def test_opencode_skills_have_matching_names_and_short_descriptions():
    from mimir.cli.opencode_setup import SKILL_DIRS

    names = [path.name for path in SKILL_DIRS]
    assert "go-service-change" in names and "verification-before-completion" in names
    assert len(names) == len(set(names))
    for path in SKILL_DIRS:
        head = re.match(r"\A---\n(.*?)\n---\n", (path / "SKILL.md").read_text(), re.S)
        assert head, path
        lines = head.group(1).splitlines()
        fields = dict(line.split(":", 1) for line in lines if re.match(r"^[a-z-]+:", line))
        assert fields["name"].strip() == path.name
        assert 0 < len(fields["description"].strip().strip('"').strip(">").strip()) <= 1024
        if path.parent.name == "vendor-skills":
            assert (path / "LICENSE").exists() and (path / "SOURCE").read_text().startswith(
                "https://"
            )


def test_opencode_install_copies_whole_skills_and_allows_each(tmp_path):
    from mimir.cli.opencode_setup import SKILL_DIRS, install

    install(tmp_path, "/bin/mimir")
    config = json.loads((tmp_path / ".config" / "opencode" / "opencode.json").read_text())
    rules = {(r["action"], r["resource"], r["effect"]) for r in config["permissions"]}
    skills = tmp_path / ".config" / "opencode" / "skills"
    for path in SKILL_DIRS:
        assert ("skill", path.name, "allow") in rules
        copied = {p.relative_to(skills / path.name) for p in (skills / path.name).rglob("*")}
        assert copied == {p.relative_to(path) for p in path.rglob("*")}
    assert ("execute", "*", "deny") in rules and ("shell", "kubectl *delete*", "deny") in rules
    assert ("webfetch", "https://www.rabbitmq.com/*", "allow") in rules
    plugin = (tmp_path / ".config" / "opencode" / "plugins" / "mimir-guard.ts").read_text()
    assert "__MIMIR__" not in plugin and "/bin/mimir" in plugin
    install(tmp_path, "/bin/mimir")
    assert len(list(skills.iterdir())) == len(SKILL_DIRS)


COMPOSE = """services:
  test-db:
    image: library/postgres:14-alpine
    environment:
      POSTGRES_USER: test_user
      POSTGRES_PASSWORD: test_pass
      POSTGRES_DB: app_test
  test-runner:
    image: golang:1.25
    depends_on:
      test-db:
        condition: service_healthy
    environment:
      GOFLAGS: "-mod=vendor"
      GOTOOLCHAIN: "local"
      TEST_DB_HOST: test-db
      TEST_DB_PORT: "5432"
      TEST_DB_USER: test_user
    command:
      - |
        migrate -path migrations up
        go test -p 1 ./...
"""


def test_the_gate_reads_the_repos_go_experiments_make_target_and_test_database(tmp_path):
    write(tmp_path / "Dockerfile", "ENV CGO_ENABLED=0 \\\n    GOEXPERIMENT=jsonv2\n")
    assert go_env(tmp_path) == {"GOEXPERIMENT": "jsonv2"}
    write(tmp_path / "Makefile", "test:\n\tgo test ./...\n")
    assert not make_target(tmp_path, "check")
    write(tmp_path / "Makefile", "check: vet\n\tgo test ./...\n")
    assert make_target(tmp_path, "check")
    write(tmp_path / "docker-compose.test.yml", COMPOSE)
    assert compose_database(tmp_path) is None
    (tmp_path / "migrations").mkdir()
    db = compose_database(tmp_path)
    assert db is not None
    assert (db.image, db.user, db.password, db.name) == (
        "library/postgres:14-alpine",
        "test_user",
        "test_pass",
        "app_test",
    )
    assert db.test_command == "go test -count=1 -p 1 ./..."
    env = database_env(db, 55001)
    assert env["TEST_DB_HOST"] == "127.0.0.1" and env["TEST_DB_PORT"] == "55001"
    assert env["PGPORT"] == "55001" and env["GOFLAGS"] == "-mod=vendor"
    assert "GOTOOLCHAIN" not in env and env["TEST_DB_USER"] == "test_user"


def test_a_check_that_did_not_run_is_never_reported_as_passing(tmp_path):
    checks = Checks(
        tmp_path,
        checks=[
            Check("go vet", "go vet ./...", True),
            Check("database", "pg", None, "Docker is not running"),
        ],
    )
    assert checks.passed and not checks.complete
    text = checks.markdown()
    assert (
        "not verified" in text and "All checks pass" not in text and "Docker is not running" in text
    )


def test_mapping_binds_to_the_session_repo_and_refuses_unknown_names(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert bound_repo("") == (None, "")
    known = SimpleNamespace(name="messaging-whatsapp", root=Path("/r/messaging-whatsapp"))

    def resolve(repo):
        if repo in ("", "messaging-whatsapp"):
            return known
        raise ValueError("unknown repository 'MergePDFTool'; known: messaging-whatsapp")

    monkeypatch.setattr("mimir.mcp.agent._resolve_repo", resolve)
    git(tmp_path, "init", "-q")
    assert bound_repo("") == (known, "")
    bound, error = bound_repo("MergePDFTool")
    assert bound is None and "known: messaging-whatsapp" in error
    seen = []

    async def fake_map(question):
        seen.append(question)
        return {"report": "the flow"}

    monkeypatch.setattr("mimir.mcp.agent.map_flow_impl", fake_map)
    text = asyncio.run(map_flow_text("how does verification work"))
    assert text.startswith("Repository: /r/messaging-whatsapp") and "the flow" in text
    assert seen == ["how does verification work\n\nRepository: messaging-whatsapp"]
    assert "known: messaging-whatsapp" in asyncio.run(map_flow_text("x", "MergePDFTool"))


@pytest.mark.skipif(
    not (
        shutil.which("go")
        and (shutil.which("deadcode") or (Path.home() / "go/bin/deadcode").exists())
    ),
    reason="needs go and deadcode",
)
def test_dead_code_fails_the_gate_only_when_the_change_adds_it(tmp_path):
    root = tmp_path / "svc"
    write(root / "go.mod", "module example.com/svc\n\ngo 1.22\n")
    write(root / "main.go", "package main\n\nfunc main() { used() }\n\nfunc used() {}\n")
    write(root / "old.go", "package main\n\nfunc oldDead() {}\n")
    git(tmp_path, "init", "-q", str(root))
    git(root, "add", ".")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "r")
    write(root / "new.go", "package main\n\nfunc newDead() {}\n")
    check = deadcode(root, changed_files(root), {}, 120)
    assert check is not None and check.passed is False
    assert "newDead" in check.output and "oldDead" not in check.output
    (root / "new.go").unlink()
    write(root / "main.go", "package main\n\nfunc main() { used() }\n\nfunc used() {}\n\n")
    assert deadcode(root, changed_files(root), {}, 120).passed is True
