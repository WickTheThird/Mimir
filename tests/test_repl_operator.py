"""The terminal as a daily driver: skills by slash, the checkout found, project rules read."""

import subprocess
from types import SimpleNamespace

from mimir.cli.coding import _bind_operator, project_instructions
from mimir.cli.repl import LIVE, _checkout_repo, _names_a_skill
from mimir.skills.installed import InstalledSkill
from mimir.tools.repo import get_repository_directory, reset_repository_directory


def test_a_slash_word_naming_an_installed_skill_is_not_a_command(tmp_path):
    skill = InstalledSkill("pptx", "decks", tmp_path / "SKILL.md", "claude")
    runner = SimpleNamespace(installed_skills=[skill])
    assert _names_a_skill("/pptx make a deck for standup", runner)
    assert not _names_a_skill("/help", runner)


def test_the_checkout_you_stand_in_becomes_an_addressable_repository(
    settings, tmp_path, monkeypatch
):
    repo = tmp_path / "invoicing"
    (repo / "pkg").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(repo / "pkg")
    reset_repository_directory()
    name = _checkout_repo(SimpleNamespace(settings=settings))
    assert name == "invoicing"
    assert get_repository_directory(settings).resolve("invoicing").root == repo.resolve()
    monkeypatch.chdir(tmp_path)
    assert _checkout_repo(SimpleNamespace(settings=settings)) is None
    reset_repository_directory()


def test_project_instructions_are_read_and_redacted(tmp_path):
    (tmp_path / "CLAUDE.md").write_text(
        "- Money is in minor units.\n- key sk-abcdefghijklmnopqrstuvwxyz123456\n"
    )
    text = project_instructions(tmp_path)
    assert text.startswith("Project instructions (CLAUDE.md):")
    assert "minor units" in text and "sk-abcdef" not in text
    assert project_instructions(tmp_path / "missing") == ""


def test_an_agent_gets_the_project_rules_profile_and_skills(tmp_path):
    (tmp_path / "AGENTS.md").write_text("- Run uv run inv test before pushing.\n")
    agent = SimpleNamespace(context="", installed=[])
    skill = InstalledSkill("pptx", "decks", tmp_path / "SKILL.md", "claude")
    runner = SimpleNamespace(operator_profile={}, installed_skills=[skill])
    _bind_operator(agent, runner, tmp_path)
    assert "Run uv run inv test" in agent.context
    assert agent.installed == [skill]


def test_cluster_requests_stay_with_the_ops_path():
    assert LIVE.search("fix the crashloop in the pods")
    assert not LIVE.search("fix the VAT rounding")
