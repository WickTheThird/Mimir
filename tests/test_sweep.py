"""The startup sweep: what it reads, what it keeps, what it never stores, and how it is used."""

import json
from pathlib import Path

from mimir.api.assistant import rule_intent
from mimir.knowledge.sweep import brief, command_shape, continuation, discover, refresh
from mimir.skills.installed import discover as discover_skills
from mimir.skills.installed import instructions, select

SECRET = "sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"


def session_lines(cwd: str) -> list[dict]:
    return [
        {"type": "custom-title", "customTitle": "Fix the VAT rounding", "cwd": cwd},
        {
            "type": "user",
            "cwd": cwd,
            "timestamp": "2026-10-28T10:00:00Z",
            "message": {"role": "user", "content": "fix the VAT rounding in invoicing"},
        },
        {
            "type": "user",
            "cwd": cwd,
            "timestamp": "2026-10-28T10:01:00Z",
            "isMeta": True,
            "message": {"role": "user", "content": "<command-name>/clear</command-name>"},
        },
        {
            "type": "assistant",
            "cwd": cwd,
            "timestamp": "2026-10-28T10:02:00Z",
            "gitBranch": "main",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {"command": f"cd {cwd} && uv run pytest -q tests/test_tax.py"},
                    },
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {"command": f"export KEY={SECRET}"},
                    },
                    {
                        "type": "tool_use",
                        "name": "Edit",
                        "input": {"file_path": f"{cwd}/invoicing/tax.py"},
                    },
                ],
            },
        },
        {
            "type": "user",
            "cwd": cwd,
            "timestamp": "2026-10-28T10:05:00Z",
            "message": {"role": "user", "content": [{"type": "text", "text": "now push it"}]},
        },
    ]


def fake_home(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "home"
    repo = tmp_path / "work" / "invoicing"
    repo.mkdir(parents=True)
    (repo / "CLAUDE.md").write_text("# Rules\n\n- **Money is in minor units.** Always.\n")
    project = home / ".claude" / "projects" / "-work-invoicing"
    (project / "memory").mkdir(parents=True)
    (project / "s1.jsonl").write_text("\n".join(json.dumps(x) for x in session_lines(str(repo))))
    (project / "memory" / "style.md").write_text(
        "---\nname: house-style\ndescription: one-line commits, no comments\n"
        "metadata:\n  type: feedback\n---\n\nKeep commits to one line.\n"
    )
    (project / "memory" / "state.md").write_text(
        "---\nname: vat-state\ndescription: VAT work in progress\n"
        "metadata:\n  type: project\n---\n\n"
        "- Next step: run the held-out set\nOther prose that mentions a next step in passing.\n"
    )
    (home / ".claude" / "CLAUDE.md").write_text("- **Never use the em dash.** Use a hyphen.\n")
    (home / ".zsh_history").write_text(": 1700000000:0;git status\n: 1700000001:0;git status\nls\n")
    skill = home / ".claude" / "skills" / "synced" / "pptx"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: pptx\ndescription: Make slide decks\n---\n\nUse python-pptx.\n"
    )
    return home, repo


def test_discover_finds_every_kind_of_source(tmp_path):
    home, repo = fake_home(tmp_path)
    kinds = {s.kind for s in discover(home, (repo,))}
    assert kinds == {"memory", "claude_session", "shell", "instructions"}


def test_the_profile_knows_the_project_its_requests_commands_and_threads(tmp_path):
    home, repo = fake_home(tmp_path)
    profile, stats = refresh(tmp_path / "store", home)
    assert stats.read == stats.seen
    project = profile["projects"][str(repo)]
    assert project["recent_requests"] == ["now push it", "fix the VAT rounding in invoicing"]
    assert project["title"] == "Fix the VAT rounding"
    assert ["pytest -q", 1, "uv run pytest -q tests/test_tax.py"] in project["commands"]
    assert project["next"] == ["- Next step: run the held-out set"]
    assert "house-style: one-line commits, no comments" in profile["how_you_work"]
    assert "**Never use the em dash.** Use a hyphen." in profile["how_you_work"]
    assert "**Money is in minor units.** Always." in profile["how_you_work"]


def test_secrets_never_reach_the_store(tmp_path):
    home, _ = fake_home(tmp_path)
    store = tmp_path / "store"
    refresh(store, home)
    stored = "".join(p.read_text() for p in store.rglob("*") if p.is_file())
    assert SECRET not in stored
    assert "[REDACTED]" in stored


def test_a_second_sweep_reads_only_what_changed_and_appends_to_a_session(tmp_path):
    home, repo = fake_home(tmp_path)
    store = tmp_path / "store"
    refresh(store, home)
    session = home / ".claude" / "projects" / "-work-invoicing" / "s1.jsonl"
    extra = {
        "type": "user",
        "cwd": str(repo),
        "timestamp": "2026-10-28T11:00:00Z",
        "message": {"role": "user", "content": "and deploy it"},
    }
    session.write_text(session.read_text() + "\n" + json.dumps(extra))
    profile, stats = refresh(store, home)
    assert stats.read == 1
    assert profile["projects"][str(repo)]["recent_requests"][0] == "and deploy it"


def test_continuation_and_brief_are_built_for_the_directory_you_are_in(tmp_path):
    home, repo = fake_home(tmp_path)
    profile, _ = refresh(tmp_path / "store", home)
    text = continuation(profile, repo / "invoicing")
    assert f"Last time in `{repo}`" in text
    assert "now push it" in text
    assert "- Next step: run the held-out set" in text
    context = brief(profile, repo)
    assert "How the operator works" in context and "Commands used here" in context
    assert (
        continuation(profile, tmp_path / "elsewhere")
        == "No earlier sessions found for this directory."
    )


def test_command_shapes_ignore_a_leading_cd():
    assert command_shape("cd /x && git push origin main") == "git push"
    assert command_shape("uv run inv test") == "inv test"
    assert command_shape(".venv/bin/python -m pytest -q") == ".venv/bin/python -m pytest"


def test_installed_skills_are_found_and_chosen_only_when_called_for(tmp_path):
    home, _ = fake_home(tmp_path)
    skills = discover_skills(home)
    assert [s.name for s in skills] == ["pptx"]
    assert [s.name for s in select(skills, "make a pptx deck for standup")] == ["pptx"]
    assert select(skills, "fix the failing test") == []
    assert "Use python-pptx." in instructions(skills)


def test_where_were_we_is_a_continue_question():
    assert rule_intent("where were we", False) == "continue"
    assert rule_intent("what was i working on in invoicing", True) == "continue"
    assert rule_intent("continue", False) == "continue"
