"""Sync Zoho Inventory contacts into res.partner."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from zoho_odoo_sync.mapping import Mapping, MappingError, Resolver
from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.errors import DuplicateZohoId, OdooAPIError
from zoho_odoo_sync.odoo.partners import PartnerRepository
from zoho_odoo_sync.sync.report import Issue, SyncReport

VALIDATION_ERROR = "odoo.exceptions.ValidationError"


def sync_contacts(
    contacts: Iterable[dict[str, Any]],
    *,
    client: OdooClient,
    mapping: Mapping,
    resolver: Resolver | None = None,
) -> SyncReport:
    """Upsert each Zoho contact; one bad record never stops the run.

    VAT policy (decision 2026-12-05): VAT numbers are copied as-is. Each partner
    is first written with Odoo's VAT check on; if Odoo rejects it with a
    ValidationError and a retry with the check off succeeds, the VAT number was
    the cause, so the partner is synced and listed as a "vat" issue.
    """
    strict = PartnerRepository(client, validate_vat=True)
    lenient = PartnerRepository(client, validate_vat=False)
    report = SyncReport(model=mapping.model)

    for contact in contacts:
        name = str(contact.get("contact_name") or "").strip()
        zoho_id = str(contact.get(mapping.key) or "?")
        try:
            out = mapping.apply(contact, resolver)
            zoho_id = out.zoho_id
            prefix = f"{mapping.source} {zoho_id}: "
            report.issues += [Issue(zoho_id, name, "mapping", w.removeprefix(prefix)) for w in out.warnings]
            try:
                _, created = strict.upsert(out.zoho_id, out.vals)
            except OdooAPIError as exc:
                if exc.name != VALIDATION_ERROR or not out.vals.get("vat"):
                    raise
                _, created = lenient.upsert(out.zoho_id, out.vals)  # raises if VAT wasn't the cause
                report.issues.append(Issue(zoho_id, name, "vat", f"{out.vals['vat']}: {_one_line(exc.message)}"))
        except (MappingError, DuplicateZohoId, OdooAPIError, ValueError) as exc:
            message = _one_line(str(exc)).removeprefix(f"{mapping.source} {zoho_id}: ")
            report.issues.append(Issue(zoho_id, name, "error", message))
            continue
        (report.created if created else report.updated).append(zoho_id)

    return report


def _one_line(text: str) -> str:
    return " ".join(text.split())
