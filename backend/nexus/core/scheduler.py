"""APScheduler wrapper for periodic/event-driven background jobs.

Per-tick LLM calls are intentionally disallowed; scheduled intervals enforce a
minimum floor so background cycles remain bounded and predictable.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger


class NexusScheduler:
    """Managed async scheduler wrapping APScheduler AsyncIOScheduler."""

    def __init__(self, timezone: str = "UTC") -> None:
        self._scheduler = AsyncIOScheduler(timezone=timezone)
        self._started = False

    @property
    def is_running(self) -> bool:
        return self._started and self._scheduler.running

    def start(self) -> None:
        if not self._started:
            self._scheduler.start()
            self._started = True

    def shutdown(self, wait: bool = False) -> None:
        if self._started:
            self._scheduler.shutdown(wait=wait)
            self._started = False

    def add_interval_job(
        self,
        job_id: str,
        func: Callable[..., Any],
        *,
        seconds: int,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        replace_existing: bool = True,
        max_instances: int = 1,
        coalesce: bool = True,
    ) -> str:
        if seconds < 1:
            raise ValueError("Scheduled interval must be >= 1 second (no per-tick scheduling).")
        trigger = IntervalTrigger(seconds=seconds)
        job = self._scheduler.add_job(
            func,
            trigger=trigger,
            id=job_id,
            args=args or [],
            kwargs=kwargs or {},
            replace_existing=replace_existing,
            max_instances=max_instances,
            coalesce=coalesce,
        )
        return str(job.id)

    def add_cron_job(
        self,
        job_id: str,
        func: Callable[..., Any],
        *,
        cron_expression: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        replace_existing: bool = True,
        max_instances: int = 1,
        coalesce: bool = True,
    ) -> str:
        trigger = CronTrigger.from_crontab(cron_expression, timezone="UTC")
        job = self._scheduler.add_job(
            func,
            trigger=trigger,
            id=job_id,
            args=args or [],
            kwargs=kwargs or {},
            replace_existing=replace_existing,
            max_instances=max_instances,
            coalesce=coalesce,
        )
        return str(job.id)

    def remove_job(self, job_id: str) -> bool:
        job = self._scheduler.get_job(job_id)
        if job is None:
            return False
        self._scheduler.remove_job(job_id)
        return True

    def list_jobs(self) -> list[dict[str, Any]]:
        return [
            {
                "job_id": job.id,
                "name": job.name,
                "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
                "trigger": str(job.trigger),
            }
            for job in self._scheduler.get_jobs()
        ]
