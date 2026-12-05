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
            expected_type = "many2many" if rule.x2many else "many2one"
            assert (fields[rule.target]["type"], fields[rule.target]["relation"]) == (expected_type, rule.lookup[0])
        elif fields[rule.target]["type"] == "selection":
            allowed = {key for key, _ in fields[rule.target]["selection"]}
            assert set(rule.value_map.values()) <= allowed, rule.target


def test_mapped_lookup_values_exist(mapping, resolver):
    """Every unit / category / tax name the YAML can produce must exist in Odoo (with its domain)."""
    missing = [
        (rule.target, name)
        for rule in mapping.rules
        if rule.lookup
        for name in {*(rule.value_map or {}).values(), *([rule.default] if rule.has_default else [])}
        if resolver.resolve(*rule.lookup, name, [list(d) for d in rule.lookup_domain] or None) is None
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
    x2m = [r.target for r in mapping.rules if r.x2many]
    plain = [f for f in out.vals if f not in m2o and f not in x2m]
    rec = products.find_by_zoho_id(out.zoho_id, [*plain, *m2o, *x2m])
    for f in plain:
        expected = out.vals[f]
        if f in ("list_price", "standard_price"):
            expected = expected or 0.0
        assert rec[f] == expected, f
    for f in m2o:
        assert rec[f][0] == out.vals[f], f
    for f in x2m:
        assert rec[f] == out.vals[f][0][2], f  # [(6, 0, ids)] reads back as ids


def test_service_gets_service_tax_and_types_are_not_mixed(client, mapping, resolver, products, new_zoho_id, load_fixture):
    record = load_fixture("zoho_inventory/item_service.json")
    record.update(item_id=new_zoho_id(), sku=None, purchase_tax_id="1", purchase_tax_percentage=23)
    pid, _ = products.upsert(*_unpack(mapping.apply(record, resolver)))
    rec = products.find_by_zoho_id(record["item_id"], ["taxes_id", "supplier_taxes_id"])
    [sale] = client.search_read("account.tax", [("id", "in", rec["taxes_id"])], ["name", "type_tax_use"])
    [purchase] = client.search_read("account.tax", [("id", "in", rec["supplier_taxes_id"])], ["name", "type_tax_use"])
    assert (sale["name"], sale["type_tax_use"]) == ("23% S", "sale")
    assert (purchase["name"], purchase["type_tax_use"]) == ("23% S", "purchase")


def test_no_zoho_tax_means_no_odoo_default_tax(mapping, resolver, products, new_zoho_id, load_fixture):
    record = load_fixture("zoho_inventory/item_minimal.json")
    record["item_id"] = new_zoho_id()
    products.upsert(*_unpack(mapping.apply(record, resolver)))
    rec = products.find_by_zoho_id(record["item_id"], ["taxes_id", "supplier_taxes_id"])
    assert (rec["taxes_id"], rec["supplier_taxes_id"]) == ([], [])


def _unpack(out):
    return out.zoho_id, out.vals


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
