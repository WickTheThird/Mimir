"""Install MIMIR into OpenCode: its tools, four short skills, commands that force them."""

from __future__ import annotations

import json
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

DEPLOY = Path(__file__).resolve().parents[3] / "deploy" / "opencode"

DESCRIPTIONS = {
    "mimir-ticket": "Turn a pasted ticket into what to do, with open questions",
    "mimir-fix": "Fix a bug or make one change, checked",
    "mimir-verify": "Check the work before calling it done",
    "mimir-live": "Investigate a live service problem, read-only",
}
COMMANDS = {
    "ticket": "mimir-ticket",
    "fix": "mimir-fix",
    "verify": "mimir-verify",
    "live": "mimir-live",
}

PERMISSIONS = [
    {"action": "skill", "resource": "*", "effect": "deny"},
    {"action": "skill", "resource": "mimir-*", "effect": "allow"},
    {"action": "websearch", "resource": "*", "effect": "deny"},
    {"action": "webfetch", "resource": "*", "effect": "deny"},
    {"action": "task", "resource": "general", "effect": "deny"},
    {"action": "opencode_*", "resource": "*", "effect": "deny"},
]
AGENTS = {"build": {"steps": 40}, "explore": {"steps": 8}}
TOOL_OUTPUT = {"max_bytes": 20000, "max_lines": 400}


def body(skill: Path) -> str:
    """A skill's instructions without its frontmatter."""
    text = skill.read_text(encoding="utf-8")
    return re.sub(r"\A---\n.*?\n---\n+", "", text, flags=re.S).strip()


def merged(config: dict[str, Any], mimir: str) -> dict[str, Any]:
    """The operator's config with MIMIR's parts added or refreshed; nothing of theirs removed."""
    out = json.loads(json.dumps(config))
    servers = out.setdefault("mcp", {}).setdefault("servers", {})
    servers["mimir"] = {
        "type": "local",
        "command": [mimir, "mcp", "--profile", "agent"],
        "environment": {"PYTHONPATH": ""},
        "timeout": {"startup": 60000, "catalog": 30000, "execution": 1200000},
    }
    rules = [
        r
        for r in out.get("permissions", [])
        if (r.get("action"), r.get("resource"))
        not in {(p["action"], p["resource"]) for p in PERMISSIONS}
    ]
    out["permissions"] = rules + PERMISSIONS
    agents = out.setdefault("agents", {})
    for name, settings in AGENTS.items():
        agents.setdefault(name, {}).update(settings)
    out["tool_output"] = {**out.get("tool_output", {}), **TOOL_OUTPUT}
    commands = out.setdefault("commands", {})
    for command, skill in COMMANDS.items():
        commands[command] = {
            "description": DESCRIPTIONS[skill],
            "template": body(DEPLOY / "skills" / skill / "SKILL.md") + "\n\nThe task:\n$ARGUMENTS",
        }
    return out


def install(home: Path | None = None, mimir: str | None = None) -> list[str]:
    """Write everything; the previous config is kept next to it. Returns what changed."""
    home = home or Path.home()
    config_dir = home / ".config" / "opencode"
    config_dir.mkdir(parents=True, exist_ok=True)
    done = []
    path = config_dir / "opencode.json"
    current = (
        json.loads(path.read_text(encoding="utf-8"))
        if path.exists()
        else {"$schema": "https://opencode.ai/config.json"}
    )
    if path.exists():
        backup = path.with_name(f"opencode.json.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(path, backup)
        done.append(f"backed up {backup}")
    binary = mimir or str(Path(sys.executable).with_name("mimir"))
    path.write_text(json.dumps(merged(current, binary), indent=2) + "\n", encoding="utf-8")
    done.append(f"updated {path}")
    for skill in sorted((DEPLOY / "skills").iterdir()):
        target = config_dir / "skills" / skill.name
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(skill / "SKILL.md", target / "SKILL.md")
        done.append(f"skill {skill.name}")
    shutil.copy2(DEPLOY / "AGENTS.md", config_dir / "AGENTS.md")
    done.append(f"updated {config_dir / 'AGENTS.md'}")
    return done


__all__ = ["AGENTS", "COMMANDS", "PERMISSIONS", "body", "install", "merged"]
