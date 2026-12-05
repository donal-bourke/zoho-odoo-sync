"""Load or remove demo data in intelligenz_dev, using the real sync path.

    .venv/bin/python scripts/demo_data.py load     # create/update demo partners and products
    .venv/bin/python scripts/demo_data.py remove   # delete everything with x_zoho_id like 'demo-%'

Demo records are the test fixtures (tests/fixtures/zoho_inventory) with stable
Zoho ids prefixed 'demo-', so loading twice updates rather than duplicates.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.odoo import OdooClient
from zoho_odoo_sync.odoo.lookup import OdooLookupResolver
from zoho_odoo_sync.settings import load_settings
from zoho_odoo_sync.sync.partners import sync_contacts
from zoho_odoo_sync.sync.products import sync_items

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "zoho_inventory"
MAPPINGS = ROOT / "config" / "mappings"
ALLOWED_DB = "intelligenz_dev"
PREFIX = "demo-"
MODELS = ("res.partner", "product.template")


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def demo_contacts() -> list[dict]:
    contacts = []
    for stem in ["business", "individual", "minimal", "vendor"]:
        c = _load(f"contact_{stem}.json")
        c["contact_id"] = f"{PREFIX}{stem}"
        contacts.append(c)
    bad = _load("contact_vendor.json")
    bad.update(contact_id=f"{PREFIX}bad-vat", contact_name="Bad VAT GmbH", tax_reg_no="DE123456789")
    return contacts + [bad]


def demo_items() -> list[dict]:
    items = []
    for path in sorted(FIXTURES.glob("item_*.json")):
        item = json.loads(path.read_text())
        item["item_id"] = f"{PREFIX}{path.stem.replace('_', '-')}"
        items.append(item)
    return items


def load(client: OdooClient) -> None:
    resolver = OdooLookupResolver(client)
    for report in (
        sync_contacts(demo_contacts(), client=client, mapping=load_mapping(MAPPINGS / "res_partner.yaml"), resolver=resolver),
        sync_items(demo_items(), client=client, mapping=load_mapping(MAPPINGS / "product_template.yaml"), resolver=resolver),
    ):
        print(report.summary(), end="\n\n")


def remove(client: OdooClient) -> None:
    for model in MODELS:
        ids = client.search(model, [("x_zoho_id", "=like", f"{PREFIX}%")], context={"active_test": False})
        if ids:
            client.unlink(model, ids)
        print(f"{model}: removed {len(ids)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["load", "remove"])
    args = parser.parse_args()
    settings = load_settings(ROOT / ".env")
    if settings.odoo_db != ALLOWED_DB:
        print(f"Refusing: ODOO_DB is {settings.odoo_db!r}; demo data only goes into {ALLOWED_DB!r}.", file=sys.stderr)
        return 2
    with OdooClient(settings) as client:
        {"load": load, "remove": remove}[args.action](client)
    return 0


if __name__ == "__main__":
    sys.exit(main())
