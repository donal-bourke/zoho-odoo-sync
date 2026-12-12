"""Set Odoo's on-hand quantity for a synced product from the Zoho item's stock."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from zoho_odoo_sync.mapping import Mapping, MappingError, Resolver, load_mapping
from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.records import ALL_RECORDS
from zoho_odoo_sync.sync.report import SyncReport

STOCK_MAPPING_FILE = Path(__file__).resolve().parents[3] / "config" / "mappings" / "stock_quant.yaml"

# Odoo's inventory mode: writing a quant's quantity creates the adjustment move.
INVENTORY_MODE = {"inventory_mode": True}
TOLERANCE = 1e-6


@lru_cache(maxsize=1)
def default_stock_mapping() -> Mapping:
    return load_mapping(STOCK_MAPPING_FILE)


def sync_stock(
    record: dict[str, Any],
    template_id: int,
    *,
    client: OdooClient,
    mapping: Mapping,
    resolver: Resolver | None,
    report: SyncReport,
) -> list[tuple[str, str]]:
    """Adjust the product's quantity in the mapped location to Zoho's; returns issues.

    Only for items Zoho tracks inventory for. Idempotent: nothing is written
    when Odoo already holds the Zoho quantity, so re-runs add no stock moves.
    """
    if record.get("track_inventory") is not True:
        return []
    prefix = f"{mapping.source} {record.get(mapping.key)}: "
    try:
        out = mapping.apply(record, resolver)
    except MappingError as exc:
        return [("stock", f"{str(exc).removeprefix(prefix)}; stock not set")]
    issues = [("stock", w.removeprefix(prefix)) for w in out.warnings]
    location_id, target = out.vals["location_id"], float(out.vals["quantity"])
    if not location_id:
        return issues  # the lookup warning says why

    variants = client.search_read(
        "product.product", [["product_tmpl_id", "=", template_id]], ["id"], context=ALL_RECORDS
    )
    if len(variants) != 1:
        return issues + [("stock", f"expected one product variant, found {len(variants)}; stock not set")]
    product_id = variants[0]["id"]

    current = on_hand(client, product_id, location_id)
    if abs(current - target) < TOLERANCE:
        report.count("stock levels", "unchanged")
        return issues

    client.create(
        "stock.quant",
        [{"product_id": product_id, "location_id": location_id, "inventory_quantity_auto_apply": target}],
        context=INVENTORY_MODE,
    )
    after = on_hand(client, product_id, location_id)
    if abs(after - target) >= TOLERANCE:
        # Odoo skips quants with a count in progress ("outdated"): leave that to a person.
        return issues + [("stock", f"Odoo did not apply {target:g} (on hand {after:g}); "
                                   "check for an unapplied count on this product in Odoo")]
    report.count("stock levels", "adjusted")
    return issues


def on_hand(client: OdooClient, product_id: int, location_id: int) -> float:
    quants = client.search_read(
        "stock.quant", [["product_id", "=", product_id], ["location_id", "=", location_id]], ["quantity"]
    )
    return sum(q["quantity"] for q in quants)
