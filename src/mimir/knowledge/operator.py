"""The operator profile and installed skills, kept current in the background for servers."""

from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path
from typing import Any

from mimir.knowledge.sweep import load_profile, refresh
from mimir.logging import get_logger
from mimir.skills.installed import InstalledSkill
from mimir.skills.installed import discover as discover_skills

log = get_logger(__name__)

STALE_AFTER_S = 900


class Operator:
    def __init__(self) -> None:
        self.profile: dict[str, Any] = {}
        self.skills: list[InstalledSkill] = []
        self.refreshed = 0.0
        self._task: asyncio.Task[None] | None = None

    def store(self, settings: Any) -> Path:
        return Path(settings.home) / "profile"

    def refresh_now(self, settings: Any) -> None:
        if not settings.knowledge.sweep:
            return
        try:
            self.profile, stats = refresh(self.store(settings))
            self.skills = discover_skills()
            self.refreshed = time.time()
            log.info("operator_profile_refreshed", sources=stats.seen, read=stats.read,
                     seconds=stats.seconds, skills=len(self.skills))
        except OSError as exc:
            log.warning("operator_profile_failed", error=str(exc))

    def current(self, settings: Any) -> dict[str, Any]:
        """The latest profile without waiting; a stale one starts a refresh behind the request."""
        if not self.profile:
            self.profile = load_profile(self.store(settings))
        idle = self._task is None or self._task.done()
        if time.time() - self.refreshed > STALE_AFTER_S and idle:
            with contextlib.suppress(RuntimeError):
                self._task = asyncio.get_running_loop().create_task(
                    asyncio.to_thread(self.refresh_now, settings))
        return self.profile


OPERATOR = Operator()


__all__ = ["OPERATOR", "Operator"]
