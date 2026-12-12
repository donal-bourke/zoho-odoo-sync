"""Generic sync loop: map each Zoho record, upsert it, collect a report."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from zoho_odoo_sync.mapping import Mapping, MappedRecord, Resolver
from zoho_odoo_sync.odoo.errors import DuplicateZohoId, OdooAPIError
from zoho_odoo_sync.sync.report import Issue, SyncReport

# An upsert step takes the mapped record and the raw Zoho record, and returns
# (created, extra issues as (kind, message)).
UpsertStep = Callable[[MappedRecord, dict[str, Any]], tuple[bool, list[tuple[str, str]]]]


def run_sync(
    records: Iterable[dict[str, Any]],
    *,
    mapping: Mapping,
    upsert: UpsertStep,
    resolver: Resolver | None = None,
    name_field: str = "name",
    report: SyncReport | None = None,
) -> SyncReport:
    """One bad record never stops the run; transport errors (Odoo down) do."""
    report = report if report is not None else SyncReport(model=mapping.model)

    for record in records:
        name = str(record.get(name_field) or "").strip()
        zoho_id = str(record.get(mapping.key) or "?")
        prefix = f"{mapping.source} {zoho_id}: "
        try:
            out = mapping.apply(record, resolver)
            zoho_id, prefix = out.zoho_id, f"{mapping.source} {out.zoho_id}: "
            report.issues += [Issue(zoho_id, name, "mapping", w.removeprefix(prefix)) for w in out.warnings]
            created, extra = upsert(out, record)
            report.issues += [Issue(zoho_id, name, kind, msg) for kind, msg in extra]
        except (DuplicateZohoId, OdooAPIError, ValueError) as exc:  # MappingError is a ValueError
            report.issues.append(Issue(zoho_id, name, "error", one_line(str(exc)).removeprefix(prefix)))
            continue
        (report.created if created else report.updated).append(zoho_id)

    return report


def one_line(text: str) -> str:
    return " ".join(text.split())
