"""Mapping a flow: commands checked before they run, a map by code, only grounded facts kept."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from mimir.api.assistant import respond
from mimir.explore import gates
from mimir.explore.agent import clean_path, ground, names_in
from mimir.explore.manual import unknown_flags
from mimir.explore.mapper import build_map, concept_words
from mimir.explore.run import explore
from mimir.explore.shell import Ran, Refused, parse, paths_of, range_start, run, tokenize, wrapped
from mimir.investigate.repos import describe
from mimir.llm.base import ChatResponse, LLMMessage
from mimir.safety.risk import classify_argv
from mimir.tools.repo import get_repository_directory, reset_repository_directory

FILES = {
    "internal/widget/engine.go": (
        "package widget\n\n"
        "type WidgetEngine struct{}\n\n"
        "func NewWidgetEngine() *WidgetEngine {\n"
        "\treturn &WidgetEngine{}\n"
        "}\n\n"
        "func (e *WidgetEngine) Spin(count int) int {\n"
        "\treturn count * 2\n"
        "}\n"
    ),
    "cmd/app/main.go": (
        "package main\n\n"
        'import "example.com/app/internal/widget"\n\n'
        "func main() {\n"
        "\tengine := widget.NewWidgetEngine()\n"
        "\tengine.Spin(3)\n"
        "}\n"
    ),
    "internal/http/server.go": (
        "package http\n\n"
        'import "example.com/app/internal/widget"\n\n'
        "func handle(e *widget.WidgetEngine) int {\n"
        "\treturn e.Spin(1)\n"
        "}\n"
    ),
    "migrations/001_widget.sql": "CREATE TABLE widget_runs (id INT, widget_count INT);\n",
    "README.md": "The app spins a widget.\n",
}


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "app"
    for path, text in FILES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    git(root.parent, "init", "-q", "-b", "main", str(root))
    git(root, "add", ".")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "app")
    return root


def test_quoting_follows_bash_and_variables_expand():
    words = [t.text for t in tokenize("""grep -n 'a b' "x $HOME" c\\ d""", {"HOME": "/h"})]
    assert words == ["grep", "-n", "a b", "x /h", "c d"]


@pytest.mark.parametrize(
    "line",
    [
        "git grep foo; rm -rf /",
        "grep x $(cat f)",
        "grep x `cat f`",
        "ls > out.txt",
        "ls && ls",
        "cat <(ls)",
        "ls =(ls)",
        "grep x f 2>/tmp/err",
    ],
)
def test_anything_beyond_one_pipeline_is_refused(line, tmp_path):
    with pytest.raises(Refused):
        parse(line, tmp_path)


def test_discarding_errors_is_allowed(tmp_path):
    parsed = parse("grep -rn x . 2>/dev/null | head -3", tmp_path)
    assert parsed.quiet and parsed.stages == [["grep", "-rn", "x", "."], ["head", "-3"]]


@pytest.mark.parametrize(
    "line",
    [
        "git push origin main",
        "git checkout -b x",
        "sed -i '' 's/a/b/' engine.go",
        "find . -name '*.go' -delete",
        "find . -exec rm {} ;",
        "cat /etc/passwd",
        "grep -e root /etc/passwd",
        "tail -f log.txt",
        "kubectl get pods -w",
        "kubectl logs api -f",
        "kubectl get secret api -o yaml",
        "kubectl delete pod api",
        "xargs rm",
        "python3 -c print",
    ],
)
def test_writes_followers_and_outside_paths_are_refused(line, repo):
    with pytest.raises(Refused):
        run(line, repo)


def test_patterns_and_flag_values_are_not_paths():
    assert paths_of(["awk", "/^func /{print}", "a.go"]) == ["a.go"]
    assert paths_of(["grep", "-e", "/v1", "f"]) == ["f"]
    assert paths_of(["git", "grep", "-n", "/v1/", "HEAD", "--", "x"]) == ["HEAD", "x"]
    assert paths_of(["head", "-n", "20", "f"]) == ["f"]
    assert paths_of(["git", "log", "-n", "5", "--", "src"]) == ["src"]


def test_a_pipeline_runs_without_a_shell_and_grep_gets_line_numbers(repo):
    ran = run("grep Spin internal/widget/engine.go | head -1", repo, numbered=True)
    assert ran.code == 0 and ran.output.startswith("9:func (e *WidgetEngine) Spin")
    assert run("git grep -c widget HEAD -- '*.go'", repo).code == 0
    ranged = run("sed -n '5,6p' internal/widget/engine.go", repo, numbered=True)
    assert ranged.output.splitlines() == [
        "5:func NewWidgetEngine() *WidgetEngine {",
        "6:\treturn &WidgetEngine{}",
    ]
    assert range_start([["sed", "-n", "5,6p", "a.go"]]) == 5
    assert range_start([["grep", "x", "a"], ["head"]]) == 0


def test_flags_are_checked_against_the_commands_own_documentation():
    text = "usage: grep [-abcEFn] [-e pattern] [--include=glob] [--max-count=num]\n -w word\n"
    assert unknown_flags(["grep", "-rnP", "x"], text) == ["-rnP"]
    assert unknown_flags(["grep", "-nE", "--include=*.go", "x"], text) == []
    assert unknown_flags(["grep", "--fancy", "x"], text) == ["--fancy"]
    assert unknown_flags(["grep", "-5", "x"], text) == []
    assert unknown_flags(["grep", "--fancy", "x"], "") == []


@pytest.mark.parametrize(
    ("argv", "risk"),
    [
        (["sed", "-n", "1,20p", "f"], "R1"),
        (["sed", "-i", "", "s/a/b/", "f"], "R3"),
        (["sed", "-Ei", "s/a/b/", "f"], "R3"),
        (["sed", "-n", "s/a/b/w out", "f"], "R3"),
        (["find", ".", "-delete"], "R3"),
        (["awk", '{print > "o"}', "f"], "R3"),
        (["awk", "$3 > 5 {print}", "f"], "R1"),
        (["git", "pull"], "R3"),
        (["git", "worktree", "list"], "R1"),
        (["git", "grep", "-O", "x"], "R3"),
        (["curl", "-X", "POST", "u"], "R3"),
        (["wget", "u"], "R3"),
        (["env", "FOO=1", "rm", "-rf", "x"], "R4"),
        (["xargs", "-n", "1", "grep", "x"], "R1"),
        (["sort", "-o", "f", "g"], "R3"),
    ],
)
def test_the_write_forms_of_read_tools_are_classified_as_writes(argv, risk):
    assert classify_argv(argv)[0].value == risk


def test_concept_words_drop_filler_and_the_repository_name():
    assert concept_words(
        "how does the coexistence flow work in messaging-whatsapp", ["messaging-whatsapp"]
    ) == ["coexistence"]
    assert concept_words("walk me through `SyncJob` retries", []) == ["SyncJob", "retries"]


def test_the_map_finds_the_core_its_callers_and_their_roles(repo):
    found = build_map(describe("app", repo), ["widget"])
    assert found.core == "internal/widget"
    roles = {a.folder: a.role for a in found.areas}
    assert roles["cmd/app"] == "entry"
    assert roles["internal/http"] == "http"
    assert roles["migrations"] == "storage"
    entry = next(a for a in found.areas if a.folder == "cmd/app")
    assert any(h.path == "cmd/app/main.go" and h.line == 6 for h in entry.calls_in)


def test_a_fact_is_code_only_when_a_line_shows_it(repo):
    exact = ground(
        {"statement": "`Spin` doubles the count", "path": "internal/widget/engine.go", "line": 9},
        repo,
        "app",
        "abc",
        [],
        "core",
    )
    assert exact.kind == "code" and exact.line == 9
    near = ground(
        {"statement": "`Spin` doubles the count", "path": "internal/widget/engine.go", "line": 7},
        repo,
        "app",
        "abc",
        [],
        "core",
    )
    assert near.kind == "code" and near.line == 9
    output = Ran(
        "git grep -n NewWidgetEngine",
        0,
        "cmd/app/main.go:6:\tengine := widget.NewWidgetEngine()",
        0.1,
        stages=[["git", "grep", "-n", "NewWidgetEngine"]],
    )
    traced = ground(
        {"statement": "main starts `NewWidgetEngine`", "path": "main.go", "line": 1},
        repo,
        "app",
        "abc",
        [output],
        "entry",
    )
    assert (traced.kind, traced.path, traced.line) == ("code", "cmd/app/main.go", 6)
    vague = ground(
        {"statement": "the engine is started at boot", "path": "cmd/app/main.go", "line": 6},
        repo,
        "app",
        "abc",
        [output],
        "entry",
    )
    assert vague.kind == "model"
    assert clean_path("HEAD:cmd/app/main.go") == "cmd/app/main.go"


class Decider:
    name = "fake"
    available = True

    def __init__(self, choices):
        self.choices = choices

    def decide(self, context, fields):
        from mimir.decide import Verdict

        return {
            f.name: Verdict(
                f.name, self.choices[f.name], 0.9, {self.choices[f.name]: 0.9, "x": 0.1}
            )
            for f in fields
            if f.name in self.choices
        }


async def test_gates_take_rules_first_then_the_decider():
    decided = await gates.needs(
        "why are the api pods restarting in prod", "", Decider({"web": "needed"})
    )
    assert decided["cluster"].how == "rule" and decided["cluster"].needed
    assert decided["web"].how == "rule" and not decided["web"].needed
    now = await gates.needs("is the sync job currently failing", "", None)
    assert now["cluster"].needed and now["cluster"].how == "rule"
    code = await gates.needs("how does billing work", "", None, cluster_available=False)
    assert code["cluster"].how == "unavailable"
    assert code["web"].how == "rule" and not code["web"].needed
    docs = await gates.needs("which kubectl verbs does Kubernetes document as read-only", "", None)
    assert docs["web"].needed and docs["cluster"].how == "default"
    vendor = await gates.needs(
        "what are Slack's rate limits for posting",
        "",
        Decider({"web": "needed", "cluster": "not_needed"}),
    )
    assert vendor["web"].how == "fake" and vendor["web"].needed and not vendor["cluster"].needed
    more = await gates.enough("q", ["a", "b", "c"], [("internal/fsm", "worker", True)], None)
    assert more.needed and more.how == "rule"
    done = await gates.enough("q", ["a", "b", "c"], [], None)
    assert not done.needed


class Router:
    def __init__(self):
        self.calls = 0

    async def chat(self, messages, options=None, purpose="", **kwargs):
        self.calls += 1
        if purpose == "explore:overview":
            return ChatResponse(content="`main` builds a `WidgetEngine` and spins it.")
        seen = [m.content for m in messages if m.role == "user" and m.content.startswith("$ ")]
        if not seen:
            reply = {"action": "run", "command": "git grep NewWidgetEngine", "facts": []}
        else:
            reply = {
                "action": "answer",
                "command": "",
                "facts": [
                    {
                        "statement": "`main` calls `NewWidgetEngine`",
                        "path": "cmd/app/main.go",
                        "line": 6,
                    },
                    {"statement": "it is all very elegant", "path": "", "line": 0},
                ],
            }
        return ChatResponse(content=json.dumps(reply))


async def test_an_exploration_maps_reads_in_parallel_and_cites(repo, tmp_path):
    result = await explore(
        "how does the widget flow work in app",
        {"app": repo},
        router=Router(),
        home=tmp_path / "home",
        explorers=2,
        rounds=1,
    )
    assert [r["name"] for r in result.repos] == ["app"]
    assert result.maps[0].core == "internal/widget"
    assert len([r for r in result.runs if r.name.startswith("app:") and r.commands]) == 2
    joins = {(f.statement, f.path, f.line) for f in result.facts if f.origin == "map"}
    assert ("`main` in `cmd/app/main.go` uses `NewWidgetEngine`", "cmd/app/main.go", 6) in joins
    assert any("defines the type `WidgetEngine`" in s for s, _, _ in joins)
    code = [f for f in result.facts if f.kind == "code" and f.origin == "explorer"]
    assert code and all(f.path == "cmd/app/main.go" and f.line == 6 for f in code)
    assert any(f.kind == "model" for f in result.facts)
    assert all(c.code == 0 for c in result.commands if not c.refused)
    text = result.markdown()
    assert "cmd/app/main.go:6@" in text and "Not verified" in text and "Where it connects" in text
    assert git(repo, "status", "--porcelain") == ""


async def test_no_repository_means_saying_so_not_guessing(tmp_path, repo):
    result = await explore(
        "how does coexistence work in elsewhere",
        {"app": repo},
        router=Router(),
        home=tmp_path / "home",
    )
    assert result.problems and not result.runs


async def test_how_something_works_through_v1_is_answered_by_the_explorers(settings, repo):
    directory = get_repository_directory(settings)
    directory.register_session("app", repo, "a test project")
    runner = SimpleNamespace(settings=settings, router=Router(), registry=None)
    parts = [
        p
        async for p in respond(
            [LLMMessage.user("how does the widget flow work in app")], runner, settings
        )
    ]
    reset_repository_directory()
    assert parts[0].text == "Understood as: how a feature flows end to end"
    assert any(p.text.startswith("Mapped ") for p in parts if p.kind == "progress")
    assert "cmd/app/main.go:6@" in parts[-1].text


def test_a_command_run_by_xargs_or_env_is_checked_on_its_own():
    assert wrapped(["xargs", "-n", "1", "grep", "-l", "x"]) == [
        ["xargs", "-n", "1"],
        ["grep", "-l", "x"],
    ]
    assert wrapped(["env", "A=1", "grep", "x"]) == [["env", "A=1"], ["grep", "x"]]
    assert wrapped(["grep", "x"]) == [["grep", "x"]]


def test_quoted_literals_and_routes_are_names_a_fact_can_rest_on(repo):
    assert names_in("calls '/api/clickhouse' via `API` and /v1/x/{id}") == [
        "API",
        "/api/clickhouse",
        "/v1/x/{id}",
    ]
    fact = ground(
        {
            "statement": "the table is named 'widget_runs'",
            "path": "migrations/001_widget.sql",
            "line": 1,
        },
        repo,
        "app",
        "abc",
        [],
        "storage",
    )
    assert fact.kind == "code"
