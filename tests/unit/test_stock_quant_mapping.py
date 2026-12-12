"""config/mappings/stock_quant.yaml: Zoho item stock_on_hand -> stock.quant on-hand quantity."""

import pytest

from tests.conftest import MAPPINGS
from zoho_odoo_sync.mapping import MappingError, load_mapping


class LocationResolver:
    def resolve(self, model, field, value, domain=None):
        assert (model, field, domain) == ("stock.location", "complete_name", None)
        return {"WH/Stock": 5}.get(value)


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "stock_quant.yaml")


def test_header(mapping):
    assert (mapping.model, mapping.source, mapping.key) == ("stock.quant", "zoho_inventory.item", "item_id")


def test_physical_stock_goes_to_wh_stock(mapping, load_fixture):
    item = load_fixture("zoho_inventory/item_goods.json")
    # Invoiced 5 but not yet shipped: accounting stock is 15, physical stock still 20.
    item.update(stock_on_hand=15.0, available_stock=15.0, actual_available_stock=20.0)
    out = mapping.apply(item, LocationResolver())
    assert out.vals == {"quantity": 20.0, "location_id": 5} and out.warnings == []


def test_zero_stock_is_zero(mapping):
    assert mapping.apply({"item_id": "1", "actual_available_stock": 0.0}, LocationResolver()).vals["quantity"] == 0


@pytest.mark.parametrize("raw", [None, "", "absent"])
def test_missing_physical_stock_is_an_error_not_zero(mapping, raw):
    record = {"item_id": "1", "stock_on_hand": 7.0}
    if raw != "absent":
        record["actual_available_stock"] = raw
    with pytest.raises(MappingError, match="quantity is required"):
        mapping.apply(record, LocationResolver())


def test_negative_stock_is_kept(mapping):
    assert mapping.apply({"item_id": "1", "actual_available_stock": -3.0}, LocationResolver()).vals["quantity"] == -3.0
