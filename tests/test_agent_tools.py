"""MIMIR's tools for a coding agent: recall past findings, read real docs, run the repo's checks."""

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from mimir.explore.docs import is_official, official_hosts, read_docs, search_queries
from mimir.knowledge.recall import markdown, recall, terms
from mimir.mcp.agent import clip, with_repo
from mimir.mcp.server import build_server
from mimir.tools.checks import changed_files, linters, run_checks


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
        "docs",
        "plan_ticket",
        "map_flow",
        "locate_error",
        "check_repo",
        "cluster",
    ]
    assert clip("x" * 20, 10).startswith("x" * 10) and "cut at 10" in clip("x" * 20, 10)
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
