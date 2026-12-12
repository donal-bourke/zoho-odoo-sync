"""Sync Zoho Inventory items into product.template, with their stock on hand."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from zoho_odoo_sync.mapping import Mapping, MappedRecord, Resolver
from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.products import ProductRepository
from zoho_odoo_sync.sync.core import run_sync
from zoho_odoo_sync.sync.report import SyncReport
from zoho_odoo_sync.sync.stock import default_stock_mapping, sync_stock


def sync_items(
    items: Iterable[dict[str, Any]],
    *,
    client: OdooClient,
    mapping: Mapping,
    resolver: Resolver | None = None,
    stock_mapping: Mapping | None = None,
) -> SyncReport:
    """Upsert each Zoho item; for stock-tracked items, then set Odoo's on-hand quantity.

    A stock problem is reported as a "stock" issue; the product itself still counts as synced.
    """
    products = ProductRepository(client)
    stock = stock_mapping or default_stock_mapping()
    report = SyncReport(model=mapping.model)

    def upsert(out: MappedRecord, record: dict[str, Any]) -> tuple[bool, list[tuple[str, str]]]:
        template_id, created = products.upsert(out.zoho_id, out.vals)
        issues = sync_stock(record, template_id, client=client, mapping=stock, resolver=resolver, report=report)
        return created, issues

    return run_sync(items, mapping=mapping, upsert=upsert, resolver=resolver, name_field="name", report=report)
