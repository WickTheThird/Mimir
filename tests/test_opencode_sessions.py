import json
import sqlite3
from pathlib import Path

import yaml

from mimir.knowledge import opencode, shared_memory
from mimir.knowledge.recall import recall
from mimir.mcp.agent import remember_impl

REPO = "/Users/someone/Documents/shop"
SCHEMA = """
CREATE TABLE session_v2 (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT, title TEXT,
  agent TEXT, model TEXT, time_created INTEGER, tokens_input INTEGER DEFAULT 0,
  tokens_output INTEGER DEFAULT 0);
CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER,
  time_created INTEGER, time_updated INTEGER, data TEXT);
"""
DAY = 1796200000000
CODEMODE_ERROR = "'import' and 'export' may appear only with 'sourceType: module' (1:0)"


def tool(name, status="completed", given=None, text="", metadata=None, error=""):
    state = {"status": status, "input": given or {}, "content": [{"type": "text", "text": text}]}
    if metadata is not None:
        state["metadata"] = metadata
    if error:
        state["error"] = {"type": "tool.execution", "message": error}
    return {"type": "tool", "name": name, "state": state}


def said(text):
    return {"type": "text", "text": text}


def build(home: Path, sessions: dict[str, dict]) -> Path:
    path = home / opencode.DATABASE
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    for sid, spec in sessions.items():
        db.execute(
            "INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?)",
            (
                sid,
                spec.get("parent"),
                spec.get("directory", REPO),
                spec.get("title", sid),
                spec.get("agent", "build"),
                json.dumps({"id": "qwen3.6-35b-64k"}),
                DAY,
                10,
                5,
            ),
        )
        for seq, (kind, data) in enumerate(spec["messages"]):
            db.execute(
                "INSERT INTO session_message VALUES(?,?,?,?,?,?,?)",
                (f"{sid}-{seq}", sid, kind, seq, DAY + seq, DAY + seq, json.dumps(data)),
            )
    db.commit()
    db.close()
    return path


def unverified_session():
    return {
        "title": "Add coupon codes",
        "messages": [
            ("user", {"text": "Add coupon codes to checkout, the coupon table quirk matters"}),
            (
                "assistant",
                {
                    "content": [
                        tool(
                            "execute",
                            given={"code": "import subprocess\nprint(1)"},
                            text=CODEMODE_ERROR,
                        ),
                        tool(
                            "webfetch",
                            status="error",
                            given={"url": "https://x.dev/a"},
                            error="StatusCode: non 2xx status code (404 GET https://x.dev/a)",
                        ),
                        tool(
                            "webfetch",
                            status="error",
                            given={"url": "https://x.dev/b"},
                            error="StatusCode: non 2xx status code (404 GET https://x.dev/b)",
                        ),
                        tool("edit", given={"filePath": f"{REPO}/coupon.go"}),
                        tool(
                            "bash",
                            given={"command": "grep -n nothing ."},
                            metadata={"exit": 1, "output": ""},
                        ),
                    ]
                },
            ),
            (
                "compaction",
                {"summary": "Coupons live in the discounts table, keyed by lowercase code"},
            ),
            ("assistant", {"content": [said("Done: coupon codes are implemented.")]}),
        ],
    }


def test_recall_finds_what_an_opencode_session_said(tmp_path):
    build(tmp_path, {"ses_a": unverified_session()})
    found = recall("discounts table lowercase", home=tmp_path)
    assert found and found[0].source == "session"
    assert found[0].where == "opencode Documents/shop"
    assert "discounts table" in found[0].text


def test_an_unverified_session_shows_every_problem(tmp_path):
    build(tmp_path, {"ses_a": unverified_session()})
    record = opencode.summarize(tmp_path, "ses_a")
    kinds = {p.split(":")[0] for p in record.problems}
    assert kinds == {"done_unverified", "repeated_error", "codemode_misuse", "never_checked"}
    assert record.outcome == "unverified"
    assert record.edited == [f"{REPO}/coupon.go"]
    assert all(f.tool != "bash" for f in record.failures)
    assert record.compactions == 1


def test_a_check_after_the_last_edit_verifies_and_drafts_a_skill(tmp_path):
    build(
        tmp_path,
        {
            "ses_b": {
                "messages": [
                    ("user", {"text": "Make quantity zero allowed in the invoice lines please"}),
                    (
                        "assistant",
                        {
                            "content": [
                                tool("edit", given={"filePath": f"{REPO}/lines.go"}),
                                tool(
                                    "execute",
                                    given={"code": "await tools.mimir.check_repo({path: '.'})"},
                                    text="**All checks pass.**",
                                ),
                                tool(
                                    "execute",
                                    given={"code": "await tools.mimir.remember({name: 'x'})"},
                                ),
                            ]
                        },
                    ),
                    ("assistant", {"content": [said("Done, all checks pass.")]}),
                ]
            }
        },
    )
    record, written = opencode.record_session(tmp_path, "ses_b")
    assert record.outcome == "verified" and record.problems == []
    assert record.tools["mimir.check_repo"] == 1 and record.notes_saved == 1
    assert [p.name for p in written] == ["SKILL.md"]


def test_a_failing_gate_drafts_a_bench_case_with_the_reviewer_findings(tmp_path):
    review = (
        "**Critical**\n- storage.go:12 writes status 'sent' outside the CHECK\n"
        "**Important**\n- None\n**Minor**\n- naming\nVerdict: not ready"
    )
    build(
        tmp_path,
        {
            "ses_c": {
                "messages": [
                    ("user", {"text": "Store the certification submissions with their status"}),
                    (
                        "assistant",
                        {"content": [tool("edit", given={"filePath": f"{REPO}/storage.go"})]},
                    ),
                    ("synthetic", {"text": f"{opencode.GATE_FAILED} on the current changes"}),
                ]
            },
            "ses_r": {
                "parent": "ses_c",
                "agent": "reviewer",
                "messages": [
                    ("assistant", {"content": [said(review)]}),
                ],
            },
        },
    )
    record, written = opencode.record_session(tmp_path, "ses_c")
    assert record.outcome == "failing"
    assert record.reviewer == "not ready"
    assert record.reviewer_findings == [
        "Critical: storage.go:12 writes status 'sent' outside the CHECK"
    ]
    case = yaml.safe_load(written[0].read_text())["cases"][0]
    assert case["id"] == "opencode-ses_c"
    assert "ended_failing: the last check after an edit failed" in case["went_wrong"]


def test_review_groups_problems_that_recur_and_skips_scratch_folders(tmp_path):
    first, second = unverified_session(), unverified_session()
    second["title"] = "Second try"
    scratch = unverified_session()
    scratch["directory"] = "/private/tmp/bench/case"
    build(tmp_path, {"ses_1": first, "ses_2": second, "ses_3": scratch})
    records = opencode.ingest(tmp_path, since_days=100000)
    text = opencode.review(records)
    assert "2 in 1 folders" in text
    assert "**codemode_misuse** (recurring, 2 sessions)" in text
    assert "webfetch x4" in text
    again = opencode.ingest(tmp_path, since_days=100000)
    assert [r.session_id for r in again] == [r.session_id for r in records]


def test_remember_writes_a_note_and_replaces_its_index_line(tmp_path):
    root = tmp_path / "shop"
    root.mkdir()
    shared_memory.remember(tmp_path, root, "Coupon table", "codes are lowercase", "body one")
    path = shared_memory.remember(tmp_path, root, "Coupon table", "codes are lower", "body two")
    index = (path.parent / "MEMORY.md").read_text().splitlines()
    assert index == ["- [Coupon table](coupon-table.md) - codes are lower"]
    assert "body two" in path.read_text() and "source: opencode" in path.read_text()


def test_context_lists_both_agents_memories_and_pinned_files(tmp_path):
    root = tmp_path / "shop"
    root.mkdir()
    claude = shared_memory.claude_folder(tmp_path, root)
    claude.mkdir(parents=True)
    (claude / "MEMORY.md").write_text("# Shop\n- [Billing flow](billing.md) — " + "x" * 300 + "\n")
    shared_memory.remember(tmp_path, root, "Coupon table", "codes are lowercase", "body")
    pinned = tmp_path / "cases.md"
    pinned.write_text("pinned case notes")
    shared_memory.pin(tmp_path, pinned, root)
    text = shared_memory.context(tmp_path, root)
    assert "- billing.md: Billing flow - xxx" in text
    assert len(next(line for line in text.splitlines() if "billing.md" in line)) == 150
    assert "- coupon-table.md: Coupon table - codes are lowercase" in text
    assert "pinned case notes" in text
    assert shared_memory.unpin(tmp_path, pinned) == [str(root.resolve())]
    assert "pinned case notes" not in shared_memory.context(tmp_path, root)


def test_remember_tool_saves_into_the_session_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root = tmp_path / "shop"
    root.mkdir()
    answer = remember_impl(
        "Register script", "register.sh needs the stored PIN", "body", repo=str(root)
    )
    assert "Saved" in answer
    notes = list((tmp_path / ".mimir" / "memory").glob("*/register-script.md"))
    assert len(notes) == 1
    found = recall("register.sh stored PIN", home=tmp_path)
    assert found and found[0].source == "memory"


def test_messages_read_content_that_opencode_keeps_in_session_part(tmp_path):
    path = build(
        tmp_path,
        {
            "ses_p": {
                "messages": [
                    ("user", {"text": "Who should answer ops questions about WhatsApp?"}),
                    ("assistant", {"content": []}),
                ]
            }
        },
    )
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, "
        "type TEXT, call_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)"
    )
    parts = [
        said("Operations answer first; write the playbook into Confluence"),
        tool("edit", given={"filePath": f"{REPO}/playbook.md"}),
    ]
    for ordinal, part in enumerate(parts):
        db.execute(
            "INSERT INTO session_part VALUES(?,?,?,?,?,?,?,?)",
            ("ses_p-1", "ses_p", ordinal, part["type"], None, DAY, DAY, json.dumps(part)),
        )
    db.commit()
    db.close()
    found = recall("playbook Confluence operations", home=tmp_path)
    assert found and "Confluence" in found[0].text
    record = opencode.summarize(tmp_path, "ses_p")
    assert record.edited == [f"{REPO}/playbook.md"]
    assert "Confluence" in record.final_text
