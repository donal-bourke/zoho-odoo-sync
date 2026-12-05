"""sync_items against a fake Odoo."""

import pytest

from tests.conftest import MAPPINGS
from tests.fakes import FakeClient, FakeResolver
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.sync.products import sync_items


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "product_template.yaml")


def test_sync_items_created_updated_and_failed(mapping, load_fixture):
    client = FakeClient()
    good = load_fixture("zoho_inventory/item_goods.json")
    bad = load_fixture("zoho_inventory/item_service.json")
    bad["unit"] = "box"
    report = sync_items([good, bad], client=client, mapping=mapping, resolver=FakeResolver())
    assert report.created == [good["item_id"]]
    [failed] = report.failed
    assert failed.zoho_id == bad["item_id"] and failed.name == "On-site Installation"
    assert failed.message.startswith("uom_id: unexpected value 'box'")
    assert report.model == "product.template"

    again = sync_items([good], client=client, mapping=mapping, resolver=FakeResolver())
    assert again.updated == [good["item_id"]] and again.issues == []
    assert len(client.records) == 1
    # Products get no VAT-skipping context.
    assert all(c[-1] is None for c in client.calls if c[0] in ("create", "write"))
