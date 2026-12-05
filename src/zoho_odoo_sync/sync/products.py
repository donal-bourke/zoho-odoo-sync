"""Sync Zoho Inventory items into product.template."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from zoho_odoo_sync.mapping import Mapping, MappedRecord, Resolver
from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.products import ProductRepository
from zoho_odoo_sync.sync.core import run_sync
from zoho_odoo_sync.sync.report import SyncReport


def sync_items(
    items: Iterable[dict[str, Any]],
    *,
    client: OdooClient,
    mapping: Mapping,
    resolver: Resolver | None = None,
) -> SyncReport:
    products = ProductRepository(client)

    def upsert(out: MappedRecord) -> tuple[bool, list[tuple[str, str]]]:
        _, created = products.upsert(out.zoho_id, out.vals)
        return created, []

    return run_sync(items, mapping=mapping, upsert=upsert, resolver=resolver, name_field="name")
