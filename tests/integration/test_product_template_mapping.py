"""product_template.yaml and sync_items against the real intelligenz_dev schema and data."""

import pytest

from tests.conftest import MAPPINGS
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.odoo.lookup import OdooLookupResolver
from zoho_odoo_sync.sync.products import sync_items

pytestmark = pytest.mark.integration

ITEMS = ["item_goods.json", "item_service.json", "item_bulk.json", "item_purchase_only.json", "item_minimal.json"]


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "product_template.yaml")


@pytest.fixture
def resolver(client):
    return OdooLookupResolver(client)


def test_target_fields_exist_and_are_writable(mapping, client):
    fields = client.fields_get(mapping.model, ["type", "readonly", "relation", "selection"])
    missing = [f for f in mapping.target_fields if f not in fields]
    assert not missing, f"product_template.yaml targets fields Odoo does not have: {missing}"
    assert not [f for f in mapping.target_fields if fields[f]["readonly"]]
    for rule in mapping.rules:
        if rule.lookup:
            assert (fields[rule.target]["type"], fields[rule.target]["relation"]) == ("many2one", rule.lookup[0])
        elif fields[rule.target]["type"] == "selection":
            allowed = {key for key, _ in fields[rule.target]["selection"]}
            assert set(rule.value_map.values()) <= allowed, rule.target


def test_mapped_lookup_values_exist(mapping, resolver):
    """Every unit / category name the YAML can produce must exist in Odoo."""
    missing = [
        (rule.target, name)
        for rule in mapping.rules
        if rule.lookup
        for name in {*(rule.value_map or {}).values(), *([rule.default] if rule.has_default else [])}
        if resolver.resolve(*rule.lookup, name) is None
    ]
    assert not missing, f"lookup targets not found in intelligenz_dev: {missing}"


@pytest.mark.parametrize("fixture", ITEMS)
def test_fixture_round_trip(fixture, mapping, resolver, products, new_zoho_id, load_fixture):
    record = load_fixture(f"zoho_inventory/{fixture}")
    record["item_id"] = new_zoho_id()
    if record.get("sku"):
        record["sku"] = f"{record['sku']}-{record['item_id'][-6:]}"
    for code in ("ean", "upc"):
        record.pop(code, None)  # barcodes must be unique in Odoo; covered by the unit tests
    out = mapping.apply(record, resolver)
    assert out.warnings == []

    pid, created = products.upsert(out.zoho_id, out.vals)
    assert created is True
    assert products.upsert(out.zoho_id, mapping.apply(record, resolver).vals) == (pid, False)

    m2o = ["categ_id", "uom_id"]
    plain = [f for f in out.vals if f not in m2o]
    rec = products.find_by_zoho_id(out.zoho_id, [*plain, *m2o])
    for f in plain:
        expected = out.vals[f]
        if f in ("list_price", "standard_price"):
            expected = expected or 0.0
        assert rec[f] == expected, f
    for f in m2o:
        assert rec[f][0] == out.vals[f], f


def test_sync_items_batch(client, mapping, resolver, products, new_zoho_id, load_fixture):
    items = []
    for name in ["item_goods.json", "item_service.json"]:
        item = load_fixture(f"zoho_inventory/{name}")
        item["item_id"] = new_zoho_id()
        item["sku"] = f"{item['sku']}-{item['item_id'][-6:]}"
        item.pop("ean", None)
        items.append(item)
    bad_unit = load_fixture("zoho_inventory/item_minimal.json")
    bad_unit.update(item_id=new_zoho_id(), unit="box")
    items.append(bad_unit)

    report = sync_items(items, client=client, mapping=mapping, resolver=resolver)
    print(report.summary())
    assert len(report.created) == 2
    [failed] = report.failed
    assert failed.zoho_id == bad_unit["item_id"] and failed.message.startswith("uom_id: unexpected value 'box'")
    assert products.find_by_zoho_id(bad_unit["item_id"]) is None

    again = sync_items(items[:2], client=client, mapping=mapping, resolver=resolver)
    assert again.created == [] and len(again.updated) == 2 and again.issues == []


def test_unique_barcode_enforced_by_odoo(mapping, resolver, products, new_zoho_id, load_fixture):
    """Two Zoho items sharing a barcode: Odoo rejects the second; sync reports it as a failure."""
    items = []
    for _ in range(2):
        item = load_fixture("zoho_inventory/item_goods.json")
        item["item_id"] = new_zoho_id()
        item["sku"] = f"DUPBC-{item['item_id'][-6:]}"
        item["ean"] = "2000000000992"
        items.append(item)
    report = sync_items(items, client=products.client, mapping=mapping, resolver=resolver)
    assert len(report.created) == 1
    assert len(report.failed) == 1
