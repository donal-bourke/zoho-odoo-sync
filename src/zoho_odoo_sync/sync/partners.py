"""Sync Zoho Inventory contacts into res.partner, with their contact persons as child contacts."""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from zoho_odoo_sync.mapping import Mapping, MappedRecord, MappingError, Resolver, load_mapping
from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.errors import DuplicateZohoId, OdooAPIError
from zoho_odoo_sync.odoo.partners import SKIP_VAT_CHECK, PartnerRepository
from zoho_odoo_sync.sync.core import one_line, run_sync
from zoho_odoo_sync.sync.report import SyncReport

VALIDATION_ERROR = "odoo.exceptions.ValidationError"
PERSON_MAPPING_FILE = Path(__file__).resolve().parents[3] / "config" / "mappings" / "res_partner_contact_person.yaml"

# Structural values for a person under a company (not field data, so not in the YAML).
PERSON_STRUCTURE = {"type": "contact", "is_company": False, "active": True}


@lru_cache(maxsize=1)
def default_person_mapping() -> Mapping:
    return load_mapping(PERSON_MAPPING_FILE)


def sync_contacts(
    contacts: Iterable[dict[str, Any]],
    *,
    client: OdooClient,
    mapping: Mapping,
    resolver: Resolver | None = None,
    person_mapping: Mapping | None = None,
) -> SyncReport:
    """Upsert each Zoho contact; one bad record never stops the run.

    VAT policy (decision 2026-12-05): VAT numbers are copied as-is. Each partner
    is first written with Odoo's VAT check on; if Odoo rejects it with a
    ValidationError and a retry with the check off succeeds, the VAT number was
    the cause, so the partner is synced and listed as a "vat" issue.

    Contact persons (decision 2026-12-08): for business contacts, each Zoho
    contact person is upserted as a child contact (keyed on its own
    contact_person_id); Zoho-linked children no longer in Zoho are archived.
    """
    strict = PartnerRepository(client, validate_vat=True)
    lenient = PartnerRepository(client, validate_vat=False)
    persons = person_mapping or default_person_mapping()
    report = SyncReport(model=mapping.model)

    def upsert(out: MappedRecord, record: dict[str, Any]) -> tuple[bool, list[tuple[str, str]]]:
        issues: list[tuple[str, str]] = []
        try:
            partner_id, created = strict.upsert(out.zoho_id, out.vals)
        except OdooAPIError as exc:
            if exc.name != VALIDATION_ERROR or not out.vals.get("vat"):
                raise
            partner_id, created = lenient.upsert(out.zoho_id, out.vals)  # raises if VAT wasn't the cause
            issues.append(("vat", f"{out.vals['vat']}: {one_line(exc.message)}"))
        if out.vals.get("is_company"):
            issues += sync_persons(record, partner_id, client=client, repo=lenient, mapping=persons,
                                   resolver=resolver, report=report)
        return created, issues

    return run_sync(contacts, mapping=mapping, upsert=upsert, resolver=resolver, name_field="contact_name",
                    report=report)


def sync_persons(
    record: dict[str, Any],
    parent_id: int,
    *,
    client: OdooClient,
    repo: PartnerRepository,
    mapping: Mapping,
    resolver: Resolver | None,
    report: SyncReport,
) -> list[tuple[str, str]]:
    """Upsert the contact's persons under ``parent_id``; archive Zoho-linked children gone from Zoho.

    Returns issues as (kind, message). A bad person never fails the company.
    """
    raw = record.get("contact_persons")
    if not isinstance(raw, list):  # not a detail record: we can't know who was removed
        return []
    issues: list[tuple[str, str]] = []
    keep: set[str] = set()
    for person in raw:
        label = " ".join(str(person.get(k) or "").strip() for k in ("first_name", "last_name")).strip() or "?"
        try:
            out = mapping.apply(person, resolver)
        except MappingError as exc:
            pid = str(person.get(mapping.key) or "")
            if pid:
                keep.add(pid)  # unmappable now, but still in Zoho: don't archive it
            issues.append(("person", f"contact person {label}: {one_line(str(exc))}"))
            continue
        keep.add(out.zoho_id)
        for w in out.warnings:
            issues.append(("person", f"contact person {label}: {w}"))
        try:
            _, created = repo.upsert(out.zoho_id, {**out.vals, **PERSON_STRUCTURE, "parent_id": parent_id})
        except (DuplicateZohoId, OdooAPIError, ValueError) as exc:
            issues.append(("person", f"contact person {label}: {one_line(str(exc))}"))
            continue
        report.count("contact persons", "created" if created else "updated")

    # Archive children that came from Zoho but are no longer listed there. Hand-made
    # children (no x_zoho_id) are left alone.
    children = client.search_read(
        "res.partner", [("parent_id", "=", parent_id)], ["id", "x_zoho_id", "active"], context=None
    )
    gone = [c["id"] for c in children if c.get("active") and c.get("x_zoho_id") and c["x_zoho_id"] not in keep]
    if gone:
        client.write("res.partner", gone, {"active": False}, context=SKIP_VAT_CHECK)
        for _ in gone:
            report.count("contact persons", "archived")
    return issues
