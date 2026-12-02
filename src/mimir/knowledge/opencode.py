"""OpenCode sessions as MIMIR's experience: what was said for recall, what went wrong for review."""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import time
from collections import Counter
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from mimir.knowledge.skill_drafts import draft_from_coding, write_draft

DATABASE = Path(".local/share/opencode/opencode.db")
EVENTS = Path(".mimir/opencode-events.jsonl")
REQUESTS = Path(".mimir/opencode-requests.jsonl")
EDIT_TOOLS = {"edit", "write", "patch", "multiedit", "apply_patch"}
SHELL_TOOLS = {"bash", "shell"}
CODEMODE_CALL = re.compile(r"tools\.([A-Za-z_][\w-]*)\.([A-Za-z_]\w*)\s*\(")
CODEMODE_BROKEN = re.compile(
    r"may appear only with 'sourceType: module'|SyntaxError|ReferenceError|TypeError"
    r"|is not defined|code: Missing key"
)
GATE_FAILED = "The repository gate (mimir.check_repo) fails"
VET_FAILED = "go vet ./... FAILED after this edit"
CHECK_PASSED = "**All checks pass.**"
CHECK_FAILED = ("**Checks fail.**", "**Checks incomplete")
DONE_WORDS = re.compile(
    r"\b(done|complete[d]?|ready|implemented|fixed|all (tests|checks) pass(ed)?)\b", re.I
)
SCRATCH = ("/tmp/", "/private/tmp/", "/private/var/folders/")
SEVERITY = re.compile(r"^\W*(critical|important)\b", re.I)
ENDS = re.compile(r"^\W*(minor|declined|verdict)\b", re.I)


@dataclass(slots=True)
class Failure:
    tool: str
    message: str
    target: str = ""

    def __post_init__(self) -> None:
        self.message = " ".join(self.message.split())
        self.target = " ".join(self.target.split())


@dataclass(slots=True)
class SessionRecord:
    session_id: str
    title: str
    directory: str
    agent: str
    model: str
    created: str
    updated_ms: int
    prompts: int = 0
    first_prompt: str = ""
    tools: dict[str, int] = field(default_factory=dict)
    failures: list[Failure] = field(default_factory=list)
    edited: list[str] = field(default_factory=list)
    compactions: int = 0
    vet_failures: int = 0
    gate_failures: int = 0
    gate_passes: int = 0
    checks: list[str] = field(default_factory=list)
    last_check_after_edit: str = ""
    final_text: str = ""
    reviewer: str = ""
    reviewer_findings: list[str] = field(default_factory=list)
    notes_saved: int = 0
    nudged: bool = False
    nonlocal_requests: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    problems: list[str] = field(default_factory=list)
    outcome: str = ""

    @property
    def repo(self) -> str:
        return Path(self.directory).name or self.directory

    @property
    def scratch(self) -> bool:
        return self.directory.startswith(SCRATCH)


def database(home: Path) -> Path:
    return Path(home) / DATABASE


def connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)


def _load(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _day(ms: int | None) -> str:
    if not ms:
        return ""
    return datetime.fromtimestamp(int(ms) / 1000, UTC).strftime("%Y-%m-%d")


def _has_parts(db: sqlite3.Connection) -> bool:
    found = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_part'"
    ).fetchone()
    return found is not None


def messages(db: sqlite3.Connection, session_id: str) -> list[tuple[str, dict[str, Any], int, int]]:
    """A session's messages in order, with content from session_part where OpenCode keeps it now."""
    parts: dict[str, list[dict[str, Any]]] = {}
    if _has_parts(db):
        for message_id, data in db.execute(
            "SELECT message_id, data FROM session_part WHERE session_id=? ORDER BY ordinal",
            (session_id,),
        ):
            parts.setdefault(message_id, []).append(_load(data))
    found = []
    for message_id, kind, data, created, updated in db.execute(
        "SELECT id, type, data, time_created, time_updated FROM session_message "
        "WHERE session_id=? ORDER BY seq",
        (session_id,),
    ):
        message = _load(data)
        if not message.get("content") and message_id in parts:
            message["content"] = parts[message_id]
        found.append((kind, message, int(created or 0), int(updated or 0)))
    return found


def _texts(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("text")
        )
    return ""


def spoken(kind: str, data: dict[str, Any]) -> list[str]:
    """What a person or the model said in one message, never tool output or reasoning."""
    if kind == "user":
        return [str(data.get("text", ""))]
    if kind == "compaction":
        return [f"Session summary: {data.get('summary', '')}"] if data.get("summary") else []
    if kind == "assistant":
        return [
            str(p.get("text", ""))
            for p in data.get("content") or []
            if isinstance(p, dict) and p.get("type") == "text"
        ]
    return []


def source_path(directory: str, session_id: str) -> Path:
    return Path("opencode") / directory.strip("/") / session_id


def label(path: Path) -> str:
    """The project an OpenCode session ran in, for a recall hit."""
    where = "/".join(path.parts[1:-1])
    return "opencode " + re.sub(r"^Users/[^/]+/", "", where)


def digests(home: Path, cache: Path) -> dict[Path, Path]:
    """One digest per OpenCode session, rebuilt only when the session has new messages."""
    path = database(home)
    if not path.is_file():
        return {}
    built: dict[Path, Path] = {}
    try:
        with closing(connect(path)) as db:
            rows = db.execute(
                "SELECT s.id, s.directory, count(m.id), max(m.time_updated) FROM session_v2 s "
                "LEFT JOIN session_message m ON m.session_id = s.id GROUP BY s.id"
            ).fetchall()
            parts = (
                dict(
                    db.execute(
                        "SELECT session_id, count(*) || ':' || max(time_updated) "
                        "FROM session_part GROUP BY session_id"
                    ).fetchall()
                )
                if _has_parts(db)
                else {}
            )
            for session_id, directory, count, updated in rows:
                out = cache / f"opencode-{session_id}.jsonl"
                stamp = f"{count}:{updated}:{parts.get(session_id, '')}"
                if not _fresh(out, stamp):
                    _write_digest(db, session_id, out, stamp)
                built[out] = source_path(str(directory), session_id)
    except sqlite3.Error:
        return built
    return built


def _fresh(out: Path, stamp: str) -> bool:
    try:
        with out.open(encoding="utf-8") as handle:
            return _load(handle.readline()).get("stamp") == stamp
    except OSError:
        return False


def _write_digest(db: sqlite3.Connection, session_id: str, out: Path, stamp: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_suffix(".partial")
    with partial.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps({"stamp": stamp, "path": f"opencode:{session_id}"}) + "\n")
        for kind, message, created, _ in messages(db, session_id):
            for text in spoken(kind, message):
                if text.strip():
                    handle.write(json.dumps({"w": _day(created), "t": text}) + "\n")
    partial.replace(out)


def _events(home: Path, name: Path, session_id: str) -> list[dict[str, Any]]:
    path = Path(home) / name
    if not path.is_file():
        return []
    found = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if session_id in line:
                entry = _load(line)
                if entry.get("session") == session_id or entry.get("sessionID") == session_id:
                    found.append(entry)
    return found


def _tool_names(part: dict[str, Any]) -> list[str]:
    name = str(part.get("name", ""))
    if name != "execute":
        return [name.replace("_", ".", 1) if name.startswith("mimir_") else name]
    code = str(((part.get("state") or {}).get("input") or {}).get("code", ""))
    calls = [f"{server}.{tool}" for server, tool in CODEMODE_CALL.findall(code)]
    return calls or ["execute"]


def _target(state: dict[str, Any]) -> str:
    given = state.get("input") or {}
    if not isinstance(given, dict):
        return ""
    for key in ("command", "filePath", "path", "pattern", "url"):
        if given.get(key):
            return str(given[key])[:160]
    return ""


def _failure(name: str, state: dict[str, Any]) -> Failure | None:
    if state.get("status") == "error":
        message = str((state.get("error") or {}).get("message", "error"))
        if re.search(r"aborted|interrupted", message, re.I):
            return None
        return Failure(name, message[:240], _target(state))
    metadata = state.get("metadata") or {}
    if name in SHELL_TOOLS and isinstance(metadata, dict):
        code = metadata.get("exit")
        command = _target(state)
        if isinstance(code, int) and code != 0 and not (code == 1 and _search_only(command)):
            tail = str(metadata.get("output", "")).strip().splitlines()[-1:] or [""]
            return Failure(name, f"exit {code}: {tail[0][:200]}", command)
    if name == "execute":
        text = _texts(state.get("content"))
        if CODEMODE_BROKEN.search(text):
            return Failure(name, text.strip().splitlines()[0][:240], "codemode script")
    return None


def _search_only(command: str) -> bool:
    return bool(re.match(r"^\s*(cd [^&;]+&&\s*)?(grep|rg|git grep|find|ls)\b", command))


def _verdict(text: str) -> str:
    lowered = text.lower()
    if re.search(r"verdict\W+not ready|\bnot ready\b", lowered):
        return "not ready"
    if re.search(r"verdict\W+ready|\bready\b", lowered):
        return "ready"
    return ""


def _findings(text: str) -> list[str]:
    found, current = [], ""
    for line in text.splitlines():
        heading = SEVERITY.match(line)
        if heading:
            current = heading.group(1).title()
            rest = line[heading.end() :].strip(" :*#-")
            if rest and rest.lower() not in ("none", "none."):
                found.append(f"{current}: {rest[:200]}")
            continue
        if line.lstrip().startswith("#") or ENDS.match(line):
            current = ""
            continue
        if current and re.match(r"^\s*([-*]|\d+\.)\s+\S", line):
            item = re.sub(r"^\s*([-*]|\d+\.)\s+", "", line).strip()
            if item.lower() not in ("none", "none."):
                found.append(f"{current}: {item[:200]}")
    return found


def _final_text(db: sqlite3.Connection, session_id: str) -> str:
    said = [m for kind, m, _, _ in messages(db, session_id) if kind == "assistant"]
    for message in reversed(said[-5:]):
        text = "\n".join(spoken("assistant", message)).strip()
        if text:
            return text
    return ""


def summarize(home: Path, session_id: str) -> SessionRecord | None:
    """Everything one OpenCode session shows about how the setup did, read from its database."""
    path = database(home)
    if not path.is_file():
        return None
    with closing(connect(path)) as db:
        row = db.execute(
            "SELECT id, title, directory, agent, model, time_created, tokens_input, "
            "tokens_output FROM session_v2 WHERE id=?",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        model = _load(row[4] or "").get("id", "") if row[4] else ""
        record = SessionRecord(
            session_id=row[0],
            title=row[1] or "",
            directory=row[2] or "",
            agent=row[3] or "",
            model=str(model),
            created=_day(row[5]),
            updated_ms=0,
            tokens_in=int(row[6] or 0),
            tokens_out=int(row[7] or 0),
        )
        _walk(db, record)
        for (child,) in db.execute("SELECT id FROM session_v2 WHERE parent_id=?", (session_id,)):
            _reviewer(record, _final_text(db, child))
        if record.agent == "reviewer":
            _reviewer(record, record.final_text)
    for event in _events(home, EVENTS, session_id):
        kind = event.get("kind")
        if kind == "gate_passed":
            record.gate_passes += 1
        elif kind == "nudge":
            record.nudged = True
    record.nonlocal_requests = sum(
        1 for e in _events(home, REQUESTS, session_id) if e.get("local") is False
    )
    record.problems = problems(record)
    record.outcome = outcome(record)
    return record


def _reviewer(record: SessionRecord, text: str) -> None:
    verdict = _verdict(text)
    if verdict:
        record.reviewer = verdict
        record.reviewer_findings = _findings(text)


def _walk(db: sqlite3.Connection, record: SessionRecord) -> None:
    tools: Counter[str] = Counter()
    edit_seen = False
    for kind, message, _, updated in messages(db, record.session_id):
        record.updated_ms = max(record.updated_ms, updated)
        if kind == "user":
            record.prompts += 1
            if not record.first_prompt:
                record.first_prompt = str(message.get("text", ""))[:4000]
        elif kind == "compaction":
            record.compactions += 1
        elif kind == "synthetic" and GATE_FAILED in str(message.get("text", "")):
            record.gate_failures += 1
            record.last_check_after_edit = "fail"
        elif kind == "assistant":
            said = "\n".join(spoken(kind, message)).strip()
            if said:
                record.final_text = said
            for part in message.get("content") or []:
                if not isinstance(part, dict) or part.get("type") != "tool":
                    continue
                state = part.get("state") or {}
                names = _tool_names(part)
                tools.update(names)
                broken = _failure(str(part.get("name", "")), state)
                if broken is not None:
                    broken.tool = names[0]
                    record.failures.append(broken)
                text = _texts(state.get("content"))
                if str(part.get("name")) in EDIT_TOOLS and state.get("status") == "completed":
                    target = _target(state)
                    if target and target not in record.edited:
                        record.edited.append(target)
                    edit_seen = True
                    record.last_check_after_edit = ""
                if VET_FAILED in text:
                    record.vet_failures += 1
                if any(n.endswith("check_repo") for n in names):
                    result = (
                        "pass"
                        if CHECK_PASSED in text
                        else "fail"
                        if any(m in text for m in CHECK_FAILED)
                        else "unknown"
                    )
                    record.checks.append(result)
                    if edit_seen:
                        record.last_check_after_edit = result
                if any(n.endswith("remember") for n in names):
                    record.notes_saved += 1
    record.tools = dict(tools.most_common())


def problems(record: SessionRecord) -> list[str]:
    """What went wrong, each as a kind and a short detail, so sessions can be grouped."""
    found = []
    if record.nonlocal_requests:
        found.append(f"left_machine: {record.nonlocal_requests} model requests not to localhost")
    if (
        record.edited
        and DONE_WORDS.search(record.final_text)
        and record.last_check_after_edit != "pass"
    ):
        found.append("done_unverified: claimed done without a passing check after the last edit")
    if record.last_check_after_edit == "fail":
        found.append("ended_failing: the last check after an edit failed")
    if record.reviewer == "not ready":
        found.append(f"reviewer_not_ready: {len(record.reviewer_findings)} findings")
    if record.vet_failures:
        found.append(f"vet_failed: go vet failed after {record.vet_failures} edits")
    repeated = Counter((f.tool, _shape(f.message)) for f in record.failures)
    for (tool, shape), count in repeated.items():
        if count >= 2:
            found.append(f"repeated_error: {tool} failed {count} times: {shape}")
    for f in record.failures:
        if re.search(r"denied|not allowed|permission", f.message, re.I):
            found.append(f"denied: {f.tool} {f.target or f.message}"[:200])
    if any(CODEMODE_BROKEN.search(f.message) for f in record.failures if f.tool == "execute"):
        found.append("codemode_misuse: wrote a script the execute tool cannot run")
    if record.compactions >= 3:
        found.append(f"long_session: {record.compactions} compactions")
    if record.edited and not record.checks and not record.gate_failures and not record.gate_passes:
        found.append("never_checked: edited files and never ran mimir.check_repo")
    return list(dict.fromkeys(found))


def _shape(message: str) -> str:
    """A failure message with paths, numbers and quoted values blanked, so repeats group."""
    text = re.sub(r"/[\w./-]+", "<path>", message)
    text = re.sub(r"\d+", "N", text)
    text = re.sub(r"(['\"`]).*?\1", "<value>", text)
    return text[:70]


def outcome(record: SessionRecord) -> str:
    if not record.edited:
        return "no changes"
    if record.last_check_after_edit == "pass" or (record.gate_passes and not record.gate_failures):
        return "verified"
    if record.last_check_after_edit == "fail":
        return "failing"
    return "unverified"


SCHEMA = """
CREATE TABLE IF NOT EXISTS opencode_sessions (
    session_id TEXT PRIMARY KEY, title TEXT, directory TEXT, agent TEXT, model TEXT,
    created TEXT, updated_ms INTEGER, outcome TEXT, tool_calls INTEGER, failures INTEGER,
    compactions INTEGER, gate_failures INTEGER, reviewer TEXT, notes_saved INTEGER,
    nonlocal_requests INTEGER, problems TEXT, record TEXT, recorded_at REAL
);
"""


def store(home: Path) -> sqlite3.Connection:
    path = Path(home) / ".mimir" / "experience.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path))
    db.executescript(SCHEMA)
    return db


def save(db: sqlite3.Connection, record: SessionRecord) -> None:
    db.execute(
        "INSERT OR REPLACE INTO opencode_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            record.session_id,
            record.title,
            record.directory,
            record.agent,
            record.model,
            record.created,
            record.updated_ms,
            record.outcome,
            sum(record.tools.values()),
            len(record.failures),
            record.compactions,
            record.gate_failures,
            record.reviewer,
            record.notes_saved,
            record.nonlocal_requests,
            json.dumps(record.problems),
            json.dumps(asdict(record)),
            time.time(),
        ),
    )
    db.commit()


def _commit(directory: str) -> str:
    try:
        run = subprocess.run(
            ["git", "-C", directory, "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return run.stdout.strip()


def drafts(home: Path, record: SessionRecord) -> list[Path]:
    """A skill draft from a verified change; a bench case draft from a session that went wrong."""
    written: list[Path] = []
    if record.scratch or not record.first_prompt:
        return written
    mimir_home = Path(home) / ".mimir"
    if record.outcome == "verified" and not record.problems:
        draft = draft_from_coding(
            record.repo,
            record.first_prompt,
            files_changed=record.edited,
            tools_used=list(record.tools),
            test_command="mimir check",
        )
        if draft is not None:
            written.append(write_draft(mimir_home, draft))
    serious = [p for p in record.problems if not p.startswith(("long_session", "vet_failed"))]
    if record.edited and serious:
        folder = mimir_home / "corpus-drafts"
        folder.mkdir(parents=True, exist_ok=True)
        case = {
            "id": f"opencode-{record.session_id[-8:]}",
            "kind": "coding_from_use",
            "repo": record.directory,
            "commit": _commit(record.directory),
            "ticket": record.first_prompt,
            "went_wrong": serious,
            "reviewer_findings": record.reviewer_findings,
            "files": record.edited,
            "acceptance": "TODO: a test failing on this change and passing on a right one",
            "tags": ["draft", "from-use", "opencode"],
        }
        path = folder / f"{case['id']}.yaml"
        path.write_text(yaml.safe_dump({"cases": [case]}, sort_keys=False, allow_unicode=True))
        written.append(path)
    return written


def record_session(home: Path, session_id: str) -> tuple[SessionRecord | None, list[Path]]:
    record = summarize(home, session_id)
    if record is None:
        return None, []
    with closing(store(home)) as db:
        save(db, record)
    return record, drafts(home, record)


def ingest(home: Path, since_days: int = 14) -> list[SessionRecord]:
    """Record every top-level session changed in the window, reusing records still current."""
    path = database(home)
    if not path.is_file():
        return []
    cutoff = int((time.time() - since_days * 86400) * 1000)
    with closing(connect(path)) as db:
        rows = db.execute(
            "SELECT s.id, max(m.time_updated) FROM session_v2 s JOIN session_message m "
            "ON m.session_id = s.id WHERE s.parent_id IS NULL GROUP BY s.id "
            "HAVING max(m.time_updated) >= ? ORDER BY min(m.time_created)",
            (cutoff,),
        ).fetchall()
    records = []
    with closing(store(home)) as kept:
        for session_id, updated in rows:
            old = kept.execute(
                "SELECT updated_ms, record FROM opencode_sessions WHERE session_id=?", (session_id,)
            ).fetchone()
            if old and old[0] == updated:
                records.append(_revive(json.loads(old[1])))
                continue
            record = summarize(home, session_id)
            if record is not None:
                save(kept, record)
                drafts(home, record)
                records.append(record)
    return records


def _revive(data: dict[str, Any]) -> SessionRecord:
    data["failures"] = [Failure(**f) for f in data.get("failures", [])]
    return SessionRecord(**data)


FIXES = {
    "left_machine": "Critical: find the provider in the request log, remove it from opencode.json.",
    "done_unverified": "Gate: the idle gate covers Go only; add this language or a rule.",
    "ended_failing": "Bench case: the draft in ~/.mimir/corpus-drafts needs an acceptance test.",
    "reviewer_not_ready": "Checklist: each finding the gate missed becomes a question or a check.",
    "vet_failed": "Fine when fixed next turn; recurring means it edits without reading callers.",
    "repeated_error": "Rule: one AGENTS.md line naming the right way, or fix the failing tool.",
    "denied": "Config: allow it in opencode.json if safe, else an AGENTS.md line not to try.",
    "codemode_misuse": "Rule: execute is JavaScript calling tools; Python or shell: shell tool.",
    "long_session": "Pin: write facts to docs/external or `mimir pin` them to survive compaction.",
    "never_checked": "Gate: the idle gate did not cover this repo; extend it or add a rule.",
}


def review(records: list[SessionRecord], include_scratch: bool = False) -> str:
    """The sessions in a table, then the problems by kind, recurring first, each with its fix."""
    shown = [r for r in records if include_scratch or not r.scratch]
    if not shown:
        return "No OpenCode sessions in this window."
    outcomes = Counter(r.outcome for r in shown)
    lines = [
        f"# OpenCode sessions: {len(shown)} in {len({r.directory for r in shown})} folders",
        "",
        "Outcomes: " + ", ".join(f"{k} {v}" for k, v in outcomes.most_common()),
        "",
        "| Session | Day | Repo | Outcome | Tools | Failures | Compactions | Reviewer | Notes "
        "| Problems |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in shown:
        kinds = ", ".join(dict.fromkeys(p.split(":")[0] for p in r.problems)) or "-"
        lines.append(
            f"| {r.title[:40] or r.session_id} | {r.created} | {r.repo} | {r.outcome} | "
            f"{sum(r.tools.values())} | {len(r.failures)} | {r.compactions} | "
            f"{r.reviewer or '-'} | {r.notes_saved} | {kinds} |"
        )
    grouped: dict[str, list[SessionRecord]] = {}
    for r in shown:
        for kind in dict.fromkeys(p.split(":")[0] for p in r.problems):
            grouped.setdefault(kind, []).append(r)
    lines += ["", "## Problems by kind", ""]
    if not grouped:
        lines.append("None.")
    for kind, hit in sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        mark = "recurring" if len(hit) > 1 else "once"
        lines.append(f"- **{kind}** ({mark}, {len(hit)} sessions): {FIXES.get(kind, '')}")
        for r in hit[:4]:
            detail = next((p for p in r.problems if p.startswith(kind)), "")
            lines.append(f"  - {r.session_id} {r.title[:50]}: {detail.split(':', 1)[-1].strip()}")
    errors = Counter((f.tool, _shape(f.message)) for r in shown for f in r.failures)
    common = [(k, n) for k, n in errors.most_common(12) if n > 1]
    if common:
        lines += ["", "## Tool failures seen more than once", ""]
        lines += [f"- {tool} x{n}: {shape}" for (tool, shape), n in common]
    findings = [f for r in shown for f in r.reviewer_findings]
    if findings:
        lines += ["", "## Reviewer findings", ""]
        lines += [f"- {f}" for f in findings[:20]]
    tools = Counter()
    for r in shown:
        tools.update(r.tools)
    mimir = {k: v for k, v in tools.items() if k.startswith(("mimir.", "gopls."))}
    lines += [
        "",
        "## Tool use",
        "",
        ", ".join(f"{k} {v}" for k, v in tools.most_common(12)),
        "",
        "MIMIR and gopls: "
        + (", ".join(f"{k} {v}" for k, v in sorted(mimir.items())) or "never called"),
    ]
    return "\n".join(lines)


def detail(record: SessionRecord) -> str:
    """One session in full: what it changed, what failed, and what went wrong."""
    lines = [
        f"# {record.title or record.session_id}",
        "",
        f"{record.session_id} in {record.directory}, {record.created}, "
        f"agent {record.agent or '-'}, model {record.model or '-'}",
        f"Outcome: {record.outcome}. Prompts {record.prompts}, "
        f"tool calls {sum(record.tools.values())}, compactions {record.compactions}, "
        f"notes saved {record.notes_saved}, "
        f"tokens {record.tokens_in} in / {record.tokens_out} out.",
        f"Checks: {', '.join(record.checks) or 'none'}; gate failures {record.gate_failures}, "
        f"gate passes {record.gate_passes}, go vet failures {record.vet_failures}.",
        f"Reviewer: {record.reviewer or 'not asked'}.",
        "",
        "## Problems",
        *([f"- {p}" for p in record.problems] or ["- none"]),
        "",
        "## Files edited",
        *([f"- {f}" for f in record.edited] or ["- none"]),
        "",
        "## Tool failures",
        *([f"- {f.tool}: {f.message} ({f.target})" for f in record.failures] or ["- none"]),
    ]
    if record.reviewer_findings:
        lines += ["", "## Reviewer findings", *[f"- {f}" for f in record.reviewer_findings]]
    lines += ["", "## Final answer", record.final_text[:2000] or "(none)"]
    return "\n".join(lines)


__all__ = [
    "SessionRecord",
    "detail",
    "digests",
    "ingest",
    "label",
    "record_session",
    "review",
    "summarize",
]
