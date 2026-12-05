"""Command line: pull from Zoho Inventory and upsert into Odoo.

    python -m zoho_odoo_sync sync contacts --db intelligenz_dev
    python -m zoho_odoo_sync sync items --db intelligenz_dev --dry-run
    python -m zoho_odoo_sync sync all --db intelligenz_dev

``--db`` must name the database in ODOO_DB: a guard against syncing into the
wrong Odoo by accident. ``--dry-run`` reads Zoho and maps every record
(lookups included) but writes nothing to Odoo.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from zoho_odoo_sync.mapping import Mapping, MappingError, load_mapping
from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.errors import ConfigError
from zoho_odoo_sync.odoo.lookup import OdooLookupResolver
from zoho_odoo_sync.settings import load_settings, load_zoho_settings
from zoho_odoo_sync.sync.partners import sync_contacts
from zoho_odoo_sync.sync.products import sync_items
from zoho_odoo_sync.zoho.client import ZohoInventoryClient

ROOT = Path(__file__).resolve().parents[2]
MAPPINGS = ROOT / "config" / "mappings"

# entity -> (mapping file, Zoho fetcher, sync function)
ENTITIES: dict[str, tuple[str, Callable[[ZohoInventoryClient], Iterable[dict[str, Any]]], Callable[..., Any]]] = {
    "contacts": ("res_partner.yaml", ZohoInventoryClient.iter_contacts, sync_contacts),
    "items": ("product_template.yaml", ZohoInventoryClient.iter_items, sync_items),
}


def dry_run(records: Iterable[dict[str, Any]], mapping: Mapping, resolver: Any, out=sys.stdout) -> int:
    """Map every record and print the Odoo values; return the number that failed to map."""
    failed = total = 0
    for record in records:
        total += 1
        try:
            mapped = mapping.apply(record, resolver)
        except MappingError as exc:
            failed += 1
            print(f"  FAIL {exc}", file=out)
            continue
        vals = {k: v for k, v in mapped.vals.items() if v is not False}
        print(f"  {mapping.source} {mapped.zoho_id} -> {mapping.model}: {vals}", file=out)
        for w in mapped.warnings:
            print(f"    warning: {w}", file=out)
    print(f"{mapping.model}: {total} read, {total - failed} mapped, {failed} failed (dry run, nothing written)", file=out)
    return failed


def main(argv: list[str] | None = None, *, env_file: str | Path = ROOT / ".env") -> int:
    parser = argparse.ArgumentParser(prog="zoho_odoo_sync", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="sync Zoho Inventory records into Odoo")
    sync.add_argument("entity", choices=[*ENTITIES, "all"])
    sync.add_argument("--db", required=True, help="Odoo database to write to; must equal ODOO_DB")
    sync.add_argument("--dry-run", action="store_true", help="map only; write nothing to Odoo")
    args = parser.parse_args(argv)

    try:
        odoo_settings = load_settings(env_file)
        zoho_settings = load_zoho_settings(env_file)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    if args.db != odoo_settings.odoo_db:
        print(f"Refusing: --db {args.db!r} does not match ODOO_DB {odoo_settings.odoo_db!r}.", file=sys.stderr)
        return 2

    entities = list(ENTITIES) if args.entity == "all" else [args.entity]
    problems = 0
    with OdooClient(odoo_settings) as odoo, ZohoInventoryClient(zoho_settings) as zoho:
        resolver = OdooLookupResolver(odoo)
        for name in entities:
            mapping_file, fetch, run = ENTITIES[name]
            mapping = load_mapping(MAPPINGS / mapping_file)
            records = list(fetch(zoho))  # fetch fully first: a Zoho error aborts before any write
            if args.dry_run:
                problems += dry_run(records, mapping, resolver)
            else:
                report = run(records, client=odoo, mapping=mapping, resolver=resolver)
                print(report.summary(), end="\n\n")
                problems += len(report.failed)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
