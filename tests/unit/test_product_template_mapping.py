"""config/mappings/product_template.yaml: Zoho Inventory item -> product.template."""

import pytest

from tests.conftest import MAPPINGS
from tests.fakes import FakeResolver
from zoho_odoo_sync.mapping import MappingError, load_mapping


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "product_template.yaml")


def apply(mapping, record):
    return mapping.apply(record, FakeResolver())


def test_header(mapping):
    assert (mapping.model, mapping.key) == ("product.template", "item_id")


def test_goods_item(mapping, load_fixture):
    out = apply(mapping, load_fixture("zoho_inventory/item_goods.json"))
    assert out.zoho_id == "460000000100001"
    assert out.warnings == []
    assert out.vals == {
        "name": "Example Widget, Blue",
        "default_code": "WID-BLU-001",
        "barcode": "2000000000015",
        "type": "consu",
        "categ_id": 1,  # Goods
        "uom_id": 1,  # pcs -> Units
        "list_price": 19.99,
        "standard_price": 8.5,
        "sale_ok": True,
        "purchase_ok": True,
        "description_sale": "Fictional blue widget for testing",
        "description_purchase": "Blue widget, carton of 1",
        "active": True,
        "taxes_id": [[6, 0, [1]]],  # sale 23% G
        "supplier_taxes_id": [[6, 0, [16]]],  # purchase 23% G
    }


def test_service_item(mapping, load_fixture):
    out = apply(mapping, load_fixture("zoho_inventory/item_service.json"))
    v = out.vals
    assert (v["type"], v["categ_id"], v["uom_id"]) == ("service", 3, 3)  # Services, Hours
    assert (v["sale_ok"], v["purchase_ok"]) == (True, False)
    assert v["standard_price"] == 0  # 0 is a price, not "empty"
    assert v["barcode"] is False
    assert v["taxes_id"] == [[6, 0, [2]]]  # 23% S, not the goods tax
    assert v["supplier_taxes_id"] == [[6, 0, []]]  # no purchase tax in Zoho


def test_bulk_item_inactive_kg_upc(mapping, load_fixture):
    v = apply(mapping, load_fixture("zoho_inventory/item_bulk.json")).vals
    assert v["uom_id"] == 12  # kg
    assert v["barcode"] == "2000000000022"  # falls back to UPC
    assert v["active"] is False
    assert (v["sale_ok"], v["purchase_ok"]) == (True, True)
    assert (v["taxes_id"], v["supplier_taxes_id"]) == ([[6, 0, [3]]], [[6, 0, [22]]])  # 13.5% G


def test_purchase_only_item(mapping, load_fixture):
    v = apply(mapping, load_fixture("zoho_inventory/item_purchase_only.json")).vals
    assert (v["sale_ok"], v["purchase_ok"]) == (False, True)
    assert v["uom_id"] == 1  # Nos -> Units
    assert v["list_price"] == 0
    assert (v["taxes_id"], v["supplier_taxes_id"]) == ([[6, 0, []]], [[6, 0, [16]]])


def test_minimal_item_defaults(mapping, load_fixture):
    out = apply(mapping, load_fixture("zoho_inventory/item_minimal.json"))
    assert out.zoho_id == "460000000100005"
    v = out.vals
    assert (v["type"], v["categ_id"], v["uom_id"], v["active"]) == ("consu", 1, 1, True)
    assert (v["sale_ok"], v["purchase_ok"]) == (True, True)
    assert (v["taxes_id"], v["supplier_taxes_id"]) == ([[6, 0, []]], [[6, 0, []]])  # no tax in Zoho
    assert out.warnings == []


def test_unknown_unit_fails_item(mapping, load_fixture):
    record = load_fixture("zoho_inventory/item_goods.json")
    record["unit"] = "box"
    with pytest.raises(MappingError, match="uom_id: unexpected value 'box'"):
        apply(mapping, record)


@pytest.mark.parametrize("field, value", [("product_type", "digital"), ("item_type", "rental")])
def test_unknown_enums_fail_item(mapping, load_fixture, field, value):
    record = load_fixture("zoho_inventory/item_goods.json")
    record[field] = value
    with pytest.raises(MappingError, match=f"unexpected value '{value}'"):
        apply(mapping, record)


def test_unknown_tax_rate_fails_item(mapping, load_fixture):
    record = load_fixture("zoho_inventory/item_goods.json")
    record["tax_percentage"] = 4.8
    with pytest.raises(MappingError, match="taxes_id: unexpected value '4.8 goods'"):
        apply(mapping, record)


def test_missing_name_fails(mapping, load_fixture):
    record = load_fixture("zoho_inventory/item_minimal.json")
    record["name"] = " "
    with pytest.raises(MappingError, match="name is required"):
        apply(mapping, record)
