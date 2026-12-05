"""Sync Zoho Inventory contacts into res.partner."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from zoho_odoo_sync.mapping import Mapping, MappedRecord, Resolver
from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.errors import OdooAPIError
from zoho_odoo_sync.odoo.partners import PartnerRepository
from zoho_odoo_sync.sync.core import one_line, run_sync
from zoho_odoo_sync.sync.report import SyncReport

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

    def upsert(out: MappedRecord) -> tuple[bool, list[tuple[str, str]]]:
        try:
            _, created = strict.upsert(out.zoho_id, out.vals)
            return created, []
        except OdooAPIError as exc:
            if exc.name != VALIDATION_ERROR or not out.vals.get("vat"):
                raise
            _, created = lenient.upsert(out.zoho_id, out.vals)  # raises if VAT wasn't the cause
            return created, [("vat", f"{out.vals['vat']}: {one_line(exc.message)}")]

    return run_sync(contacts, mapping=mapping, upsert=upsert, resolver=resolver, name_field="contact_name")
