"""Install MIMIR into OpenCode: local models only, its tools, skills, reviewer and guard plugin."""

from __future__ import annotations

import json
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

DEPLOY = Path(__file__).resolve().parents[3] / "deploy" / "opencode"
SKILL_DIRS = sorted(
    path
    for folder in (DEPLOY / "skills", DEPLOY / "vendor-skills")
    if folder.exists()
    for path in folder.iterdir()
    if (path / "SKILL.md").exists()
)
DOCS = [
    "https://developers.facebook.com/*",
    "https://www.rabbitmq.com/*",
    "https://www.postgresql.org/docs/*",
    "https://pkg.go.dev/*",
    "https://go.dev/*",
    "https://kubernetes.io/docs/*",
]
CLUSTER_CHANGES = [
    *(
        f"kubectl *{verb}*"
        for verb in (
            "delete",
            "apply",
            "create",
            "edit",
            "patch",
            "replace",
            "scale",
            "annotate",
            "rollout restart",
            "rollout undo",
            "exec",
            "port-forward",
            "drain",
            "cordon",
            "taint",
        )
    ),
    "kubectl *label *",
    "kubectl *set *",
    "kubectl *cp *",
    *(f"helm *{verb}*" for verb in ("install", "upgrade", "rollback", "uninstall", "delete")),
]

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

MODEL_ID = "qwen3-8-27b-128k"
MODEL = f"ollama/{MODEL_ID}"
MODEL_ENTRY = {
    "name": "Qwen3.8 27B 128K (local)",
    "limit": {"context": 131072, "output": 16384},
}
PERMISSIONS = [
    {"action": "skill", "resource": "*", "effect": "deny"},
    {"action": "skill", "resource": "mimir-*", "effect": "allow"},
    *({"action": "skill", "resource": path.name, "effect": "allow"} for path in SKILL_DIRS),
    {"action": "websearch", "resource": "*", "effect": "deny"},
    {"action": "webfetch", "resource": "*", "effect": "deny"},
    *({"action": "webfetch", "resource": url, "effect": "allow"} for url in DOCS),
    *({"action": "shell", "resource": command, "effect": "deny"} for command in CLUSTER_CHANGES),
    {"action": "task", "resource": "general", "effect": "deny"},
    {"action": "opencode_*", "resource": "*", "effect": "deny"},
    {"action": "execute", "resource": "*", "effect": "deny"},
    {"action": "automation_*", "resource": "*", "effect": "deny"},
    {"action": "generate_*", "resource": "*", "effect": "deny"},
    {"action": "opencode_worktree_*", "resource": "*", "effect": "deny"},
]
REVIEWER_PERMISSIONS = [
    {"action": "edit", "resource": "*", "effect": "deny"},
    {"action": "shell", "resource": "*", "effect": "deny"},
    {"action": "shell", "resource": "git diff*", "effect": "allow"},
    {"action": "shell", "resource": "git status*", "effect": "allow"},
    {"action": "shell", "resource": "git show*", "effect": "allow"},
    {"action": "shell", "resource": "git log*", "effect": "allow"},
    {"action": "webfetch", "resource": "*", "effect": "deny"},
]
AGENTS = {
    "build": {"steps": 40},
    "explore": {"steps": 8},
    "compaction": {"model": MODEL},
    "title": {"model": MODEL},
    "summary": {"model": MODEL},
}
TOOL_OUTPUT = {"max_bytes": 20000, "max_lines": 400}
DOCS_SERVER = {
    "type": "local",
    "command": ["npx", "-y", "@arabold/docs-mcp-server@3.5.0", "--read-only", "--no-telemetry"],
    "environment": {
        "OPENAI_API_KEY": "ollama",
        "OPENAI_API_BASE": "http://127.0.0.1:11434/v1",
        "DOCS_MCP_EMBEDDING_MODEL": "nomic-embed-text:latest",
        "DOCS_MCP_TELEMETRY": "false",
    },
    "disabled": True,
    "timeout": {"startup": 120000},
}


def body(skill: Path) -> str:
    """A skill's instructions without its frontmatter."""
    text = skill.read_text(encoding="utf-8")
    return re.sub(r"\A---\n.*?\n---\n+", "", text, flags=re.S).strip()


def gopls_binary() -> str:
    found = shutil.which("gopls")
    fallback = Path.home() / "go" / "bin" / "gopls"
    return found or (str(fallback) if fallback.exists() else "")


def merged(config: dict[str, Any], mimir: str, gopls: str = "") -> dict[str, Any]:
    """The operator's config with MIMIR's parts added or refreshed; nothing of theirs removed."""
    out = json.loads(json.dumps(config))
    out["model"] = MODEL
    out["share"] = "disabled"
    out["formatter"] = True
    provider = out.setdefault("provider", {}).setdefault("ollama", {})
    provider.setdefault("npm", "@ai-sdk/openai-compatible")
    provider.setdefault("name", "Ollama (local)")
    provider.setdefault("options", {"baseURL": "http://127.0.0.1:11434/v1"})
    provider.setdefault("models", {})[MODEL_ID] = MODEL_ENTRY
    servers = out.setdefault("mcp", {}).setdefault("servers", {})
    if gopls:
        servers["gopls"] = {
            "type": "local",
            "command": [gopls, "mcp"],
            "timeout": {"startup": 120000},
        }
    servers.setdefault("docs", DOCS_SERVER)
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
    agents["reviewer"] = {
        "description": "Reviews the current change against the ticket, read-only",
        "mode": "subagent",
        "model": MODEL,
        "steps": 40,
        "system": (DEPLOY / "agents" / "reviewer.md").read_text(encoding="utf-8").strip(),
        "permissions": REVIEWER_PERMISSIONS,
    }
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
    path.write_text(
        json.dumps(merged(current, binary, gopls_binary()), indent=2) + "\n", encoding="utf-8"
    )
    done.append(f"updated {path}")
    plugins = config_dir / "plugins"
    plugins.mkdir(parents=True, exist_ok=True)
    for plugin in sorted((DEPLOY / "plugins").glob("*.ts")):
        text = plugin.read_text(encoding="utf-8").replace("__MIMIR__", binary)
        (plugins / plugin.name).write_text(text, encoding="utf-8")
        done.append(f"plugin {plugin.name}")
    for skill in SKILL_DIRS:
        target = config_dir / "skills" / skill.name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(skill, target)
        done.append(f"skill {skill.name}")
    shutil.copy2(DEPLOY / "AGENTS.md", config_dir / "AGENTS.md")
    done.append(f"updated {config_dir / 'AGENTS.md'}")
    return done


__all__ = ["AGENTS", "COMMANDS", "MODEL", "PERMISSIONS", "body", "install", "merged"]
