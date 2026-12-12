"""stock_quant.yaml against the real intelligenz_dev schema (no stock is written: moves can't be deleted)."""

import pytest

from tests.conftest import MAPPINGS
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.odoo.lookup import OdooLookupResolver

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "stock_quant.yaml")


def test_fields_and_location_exist(mapping, client):
    fields = client.fields_get("stock.quant", ["type", "relation"])
    assert {"product_id", "location_id", "quantity", "inventory_quantity_auto_apply"} <= set(fields)
    [location] = [r for r in mapping.rules if r.target == "location_id"]
    assert fields["location_id"]["relation"] == location.lookup[0]
    location_id = OdooLookupResolver(client).resolve(*location.lookup, location.value)
    assert location_id, f"no stock.location {location.value!r} in intelligenz_dev"
    [row] = client.search_read("stock.location", [["id", "=", location_id]], ["usage"])
    assert row["usage"] == "internal"


def test_api_user_can_adjust_inventory(client):
    # inventory_mode is ignored (silently) for users outside the Inventory user group.
    uid = client.call("res.users", "context_get")["uid"]
    assert client.call("res.users", "has_group", ids=[uid], group_ext_id="stock.group_stock_user")
