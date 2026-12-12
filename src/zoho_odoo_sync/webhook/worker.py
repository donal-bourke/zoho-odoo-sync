"""Worker: take queued webhook jobs, re-read the record from Zoho, upsert into Odoo."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from zoho_odoo_sync.mapping import Mapping
from zoho_odoo_sync.sync.core import one_line
from zoho_odoo_sync.webhook.queue import Job, JobQueue
from zoho_odoo_sync.zoho.client import ZohoAPIError

log = logging.getLogger(__name__)

# Zoho answers "record does not exist" (e.g. deleted after the webhook fired) with HTTP 404.
NOT_FOUND = 404


@dataclass(frozen=True)
class Handler:
    """How to sync one entity: Zoho detail endpoint + mapping + sync function."""

    resource: str  # Zoho list/detail path, e.g. "items"
    key: str  # key of the record in the detail response, e.g. "item"
    mapping: Mapping
    sync: Callable[..., Any]  # sync_items / sync_contacts


class Worker:
    def __init__(self, queue: JobQueue, *, zoho: Any, odoo: Any, resolver: Any, handlers: dict[str, Handler]) -> None:
        self.queue = queue
        self.zoho = zoho
        self.odoo = odoo
        self.resolver = resolver
        self.handlers = handlers

    def process(self, job: Job) -> str:
        """Run one job; returns its new status. Never raises."""
        handler = self.handlers.get(job.entity)
        if handler is None:
            return self._fail(job, f"no handler for entity {job.entity!r}", permanent=True)
        try:
            record = self.zoho.get_detail(handler.resource, job.zoho_id, handler.key)
        except ZohoAPIError as exc:
            return self._fail(job, f"Zoho: {exc}", permanent=exc.status_code == NOT_FOUND)
        except Exception as exc:  # network, auth refresh, ...: retry
            return self._fail(job, f"Zoho: {type(exc).__name__}: {exc}")

        try:
            report = handler.sync([record], client=self.odoo, mapping=handler.mapping, resolver=self.resolver)
        except Exception as exc:  # Odoo unreachable etc.: retry
            return self._fail(job, f"Odoo: {type(exc).__name__}: {exc}")

        if report.failed:
            return self._fail(job, "; ".join(one_line(i.message) for i in report.failed))
        for issue in report.issues:
            log.warning("%s %s: %s warning: %s", job.entity, job.zoho_id, issue.kind, issue.message)
        self.queue.done(job)
        action = "created" if report.created else "updated"
        log.info("%s %s synced (%s %s)", job.entity, job.zoho_id, handler.mapping.model, action)
        return "done"

    def _fail(self, job: Job, error: str, *, permanent: bool = False) -> str:
        status = self.queue.failed(job, error, permanent=permanent)
        level = logging.ERROR if status == "dead" else logging.WARNING
        log.log(level, "%s %s failed (attempt %d, now %s): %s", job.entity, job.zoho_id, job.attempts + 1, status, error)
        return status

    def run_once(self) -> int:
        """Process every job that is due now; returns how many ran."""
        n = 0
        while (job := self.queue.claim()) is not None:
            self.process(job)
            n += 1
        return n

    def run_forever(self, stop: threading.Event, poll_interval: float = 2.0) -> None:
        while not stop.is_set():
            try:
                ran = self.run_once()
            except Exception:  # never let the worker thread die
                log.exception("worker loop error")
                ran = 0
            if not ran:
                stop.wait(poll_interval)
