"""Webhook worker: Zoho re-read, real mapping + upsert against a fake Odoo, failure handling."""

import httpx
import pytest

from tests.conftest import MAPPINGS
from tests.fakes import FakeClient, FakeResolver
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.sync.products import sync_items
from zoho_odoo_sync.webhook.queue import MAX_ATTEMPTS, JobQueue
from zoho_odoo_sync.webhook.worker import Handler, Worker
from zoho_odoo_sync.zoho.client import ZohoAPIError


class FakeZoho:
    def __init__(self, records=None, error=None):
        self.records = records or {}
        self.error = error
        self.calls = []

    def get_detail(self, resource, record_id, key):
        self.calls.append((resource, record_id, key))
        if self.error:
            raise self.error
        if record_id not in self.records:
            raise ZohoAPIError(404, 1002, "Item does not exist.")
        return self.records[record_id]


@pytest.fixture
def queue(tmp_path):
    q = JobQueue(tmp_path / "q.sqlite3", clock=lambda: 0.0)  # frozen clock: retries are never due again
    yield q
    q.close()


@pytest.fixture(scope="module")
def items_handler():
    return Handler("items", "item", load_mapping(MAPPINGS / "product_template.yaml"), sync_items)


def make_worker(queue, zoho, handler, odoo=None):
    return Worker(queue, zoho=zoho, odoo=odoo or FakeClient(), resolver=FakeResolver(), handlers={"items": handler})


def test_webhook_job_creates_then_updates_product(queue, items_handler, load_fixture):
    item = load_fixture("zoho_inventory/item_goods.json")
    zoho, odoo = FakeZoho({item["item_id"]: item}), FakeClient()
    worker = make_worker(queue, zoho, items_handler, odoo)

    queue.enqueue("items", item["item_id"])
    assert worker.run_once() == 1
    assert zoho.calls == [("items", item["item_id"], "item")]  # re-read from Zoho, not taken from the payload
    [rec] = odoo.records.values()
    assert rec["x_zoho_id"] == item["item_id"] and rec["name"] == item["name"]

    item["name"] = "Renamed in Zoho"
    queue.enqueue("items", item["item_id"])
    worker.run_once()
    assert len(odoo.records) == 1 and next(iter(odoo.records.values()))["name"] == "Renamed in Zoho"
    assert queue.counts() == {"pending": 0, "running": 0, "done": 2, "dead": 0}


def test_record_gone_from_zoho_is_dead_lettered_at_once(queue, items_handler):
    worker = make_worker(queue, FakeZoho(), items_handler)
    queue.enqueue("items", "404")
    worker.run_once()
    [(_, entity, zoho_id, attempts, error)] = queue.dead()
    assert (entity, zoho_id, attempts) == ("items", "404", 1) and "does not exist" in error


def test_network_error_is_retried(queue, items_handler):
    worker = make_worker(queue, FakeZoho(error=httpx.ConnectError("down")), items_handler)
    queue.enqueue("items", "1")
    worker.run_once()
    assert queue.counts()["pending"] == 1 and queue.dead() == []


def test_mapping_failure_dead_letters_after_max_attempts(tmp_path, items_handler, load_fixture):
    item = load_fixture("zoho_inventory/item_goods.json")
    item["unit"] = "box"  # no Odoo UoM: the sync reports it as failed
    now = [0.0]
    queue = JobQueue(tmp_path / "q.sqlite3", clock=lambda: now[0])
    worker = make_worker(queue, FakeZoho({item["item_id"]: item}), items_handler)
    queue.enqueue("items", item["item_id"])
    for _ in range(MAX_ATTEMPTS):
        worker.run_once()
        now[0] += 10_000
    [(_, _, _, attempts, error)] = queue.dead()
    assert attempts == MAX_ATTEMPTS and "uom_id" in error
    queue.close()


def test_odoo_down_is_retried(queue, items_handler, load_fixture):
    item = load_fixture("zoho_inventory/item_goods.json")

    class DownOdoo(FakeClient):
        def search_read(self, *a, **k):
            raise httpx.ConnectError("odoo down")

        search = search_read

    worker = make_worker(queue, FakeZoho({item["item_id"]: item}), items_handler, DownOdoo())
    queue.enqueue("items", item["item_id"])
    worker.run_once()
    assert queue.counts()["pending"] == 1


def test_unknown_entity_dead_lettered(queue, items_handler):
    worker = make_worker(queue, FakeZoho(), items_handler)
    queue.enqueue("invoices", "1")
    worker.run_once()
    assert queue.counts()["dead"] == 1
