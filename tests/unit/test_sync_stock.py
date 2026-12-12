"""sync_stock / sync_items stock step against a fake Odoo that models stock.quant."""

import itertools

import pytest

from tests.conftest import MAPPINGS
from tests.fakes import FakeResolver
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.sync.products import sync_items
from zoho_odoo_sync.sync.report import SyncReport
from zoho_odoo_sync.sync.stock import INVENTORY_MODE, sync_stock

WH_STOCK = 5


class Resolver(FakeResolver):
    def resolve(self, model, field, value, domain=None):
        if model == "stock.location":
            return {"WH/Stock": WH_STOCK}.get(value)
        return super().resolve(model, field, value, domain)


class StockClient:
    """product.template / product.product / stock.quant, '=' domains only."""

    def __init__(self, *, variants_per_template=1, refuse_apply=False):
        self.tables = {"product.template": {}, "product.product": {}, "stock.quant": {}}
        self.ids = itertools.count(1)
        self.variants_per_template = variants_per_template
        self.refuse_apply = refuse_apply  # Odoo skipping an outdated quant
        self.calls = []

    def _match(self, model, domain):
        return [(i, r) for i, r in self.tables[model].items() if all(r.get(f) == v for f, _, v in domain)]

    def search(self, model, domain, *, limit=None, context=None):
        return [i for i, _ in self._match(model, domain)][:limit]

    def search_read(self, model, domain, fields=None, *, limit=None, order=None, context=None):
        rows = self._match(model, domain)[:limit]
        return [{"id": i, **{f: r.get(f) for f in fields or [] if f != "id"}} for i, r in rows]

    def create(self, model, vals_list, *, context=None):
        self.calls.append(("create", model, vals_list, context))
        new = []
        for vals in vals_list:
            if model == "stock.quant":
                assert context == INVENTORY_MODE
                [quant] = [r for r in self.tables[model].values()
                           if (r["product_id"], r["location_id"]) == (vals["product_id"], vals["location_id"])] or [None]
                if quant is None:
                    quant = {"product_id": vals["product_id"], "location_id": vals["location_id"], "quantity": 0.0}
                    self.tables[model][next(self.ids)] = quant
                if not self.refuse_apply:
                    quant["quantity"] = vals["inventory_quantity_auto_apply"]
                continue
            rid = next(self.ids)
            self.tables[model][rid] = dict(vals)
            new.append(rid)
            if model == "product.template":
                for _ in range(self.variants_per_template):
                    self.tables["product.product"][next(self.ids)] = {"product_tmpl_id": rid}
        return new

    def write(self, model, ids, vals, *, context=None):
        self.calls.append(("write", model, ids, vals, context))
        for i in ids:
            self.tables[model][i].update(vals)
        return True

    def quant_writes(self):
        return [c for c in self.calls if c[:2] == ("create", "stock.quant")]

    def on_hand(self):
        return {r["product_id"]: r["quantity"] for r in self.tables["stock.quant"].values()}


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "product_template.yaml")


@pytest.fixture
def item(load_fixture):
    item = load_fixture("zoho_inventory/item_goods.json")
    item.update(track_inventory=True, stock_on_hand=390.0, actual_available_stock=400.0)
    return item


def run(client, mapping, items):
    return sync_items(items, client=client, mapping=mapping, resolver=Resolver())


def test_stock_on_hand_set_once_then_unchanged(mapping, item):
    client = StockClient()
    report = run(client, mapping, [item])
    assert report.created == [item["item_id"]] and report.issues == []
    [template] = client.tables["product.template"].values()
    assert template["is_storable"] is True
    [variant_id] = client.tables["product.product"]
    assert client.on_hand() == {variant_id: 400.0}
    [(_, _, [vals], _)] = client.quant_writes()
    assert vals == {"product_id": variant_id, "location_id": WH_STOCK, "inventory_quantity_auto_apply": 400.0}
    assert report.related["stock levels"] == {"adjusted": 1}
    assert "stock levels: 1 adjusted, 0 unchanged" in report.summary()

    again = run(client, mapping, [item])  # idempotent: no second adjustment move
    assert again.related["stock levels"] == {"unchanged": 1} and len(client.quant_writes()) == 1

    item["actual_available_stock"] = 0  # all shipped in Zoho
    run(client, mapping, [item])
    assert client.on_hand() == {variant_id: 0}


def test_untracked_items_get_no_stock(mapping, item):
    client = StockClient()
    item["track_inventory"] = False
    report = run(client, mapping, [item])
    assert report.issues == [] and client.quant_writes() == [] and "stock levels" not in report.related


@pytest.mark.parametrize("client, message", [
    (StockClient(variants_per_template=2), "expected one product variant, found 2"),
    (StockClient(refuse_apply=True), "Odoo did not apply 400 (on hand 0)"),
])
def test_stock_problems_are_issues_not_failures(mapping, item, client, message):
    report = run(client, mapping, [item])
    assert report.created == [item["item_id"]] and report.failed == []
    [issue] = report.of_kind("stock")
    assert issue.message.startswith(message)
    assert "Stock not set (product synced)" in report.summary()


def test_missing_physical_stock_is_a_stock_issue_and_odoo_is_untouched(mapping, item):
    client = StockClient()
    del item["actual_available_stock"]
    report = run(client, mapping, [item])
    assert report.created == [item["item_id"]] and report.failed == []
    [issue] = report.of_kind("stock")
    assert issue.message.startswith("quantity is required") and issue.message.endswith("stock not set")
    assert client.quant_writes() == []


def test_unknown_location_is_a_stock_issue(item):
    client = StockClient()
    tid = client.create("product.template", [{"name": "x"}])[0]
    stock = load_mapping(MAPPINGS / "stock_quant.yaml")
    report = SyncReport(model="product.template")

    class NoLocation:
        def resolve(self, *a, **k):
            return None

    issues = sync_stock(item, tid, client=client, mapping=stock, resolver=NoLocation(), report=report)
    assert [k for k, _ in issues] == ["stock"] and "no stock.location with complete_name='WH/Stock'" in issues[0][1]
    assert client.quant_writes() == []
