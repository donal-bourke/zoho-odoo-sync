"""Webhook receiver over real HTTP on localhost: auth, payload formats, queueing."""

import json
import threading
from urllib.parse import urlencode

import httpx
import pytest

from zoho_odoo_sync.webhook.queue import JobQueue
from zoho_odoo_sync.webhook.server import (
    MAX_STOCK_ITEMS,
    extract_stock_item_ids,
    extract_zoho_id,
    find_all_ids,
    find_id,
    make_server,
)

TOKEN = "t" * 40


@pytest.fixture
def queue(tmp_path):
    q = JobQueue(tmp_path / "q.sqlite3")
    yield q
    q.close()


@pytest.fixture
def base_url(queue):
    server = make_server(queue, TOKEN, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def post(base_url, path, *, token=TOKEN, **kwargs):
    headers = kwargs.pop("headers", {})
    if token is not None:
        headers["X-Webhook-Token"] = token
    return httpx.post(base_url + path, headers=headers, timeout=5, **kwargs)


def pending(queue):
    out = []
    while (job := queue.claim()) is not None:
        out.append((job.entity, job.zoho_id))
    return out


def test_json_item_payload_is_queued(base_url, queue):
    r = post(base_url, "/zoho/webhook/items", json={"item": {"item_id": "1402886000000068598", "name": "x"}})
    assert r.status_code == 202 and r.json()["message"] == "queued"
    assert pending(queue) == [("items", "1402886000000068598")]


def test_form_jsonstring_contact_payload(base_url, queue):
    body = urlencode({"JSONString": json.dumps({"contact": {"contact_id": 77}})})
    r = post(base_url, "/zoho/webhook/contacts", content=body,
             headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 202
    assert pending(queue) == [("contacts", "77")]


def test_token_in_query_and_id_in_query(base_url, queue):
    r = post(base_url, f"/zoho/webhook/items?token={TOKEN}&item_id=5", token=None)
    assert r.status_code == 202
    assert pending(queue) == [("items", "5")]


@pytest.mark.parametrize("token", [None, "", "wrong", TOKEN + "x"])
def test_bad_token_rejected_and_nothing_queued(base_url, queue, token):
    r = post(base_url, "/zoho/webhook/items", token=token, json={"item_id": "1"})
    assert r.status_code == 401
    assert pending(queue) == []


def test_unknown_entity_and_path(base_url):
    assert post(base_url, "/zoho/webhook/invoices", json={"invoice_id": "1"}).status_code == 404
    assert post(base_url, "/other", json={}).status_code == 404


def test_missing_or_bad_id_is_400(base_url, queue):
    assert post(base_url, "/zoho/webhook/items", json={"name": "no id"}).status_code == 400
    assert post(base_url, "/zoho/webhook/items", json={"item_id": "1; DROP TABLE"}).status_code == 400
    assert post(base_url, "/zoho/webhook/items", content=b"not json").status_code == 400
    assert pending(queue) == []


def test_oversized_body_rejected(base_url, queue):
    r = post(base_url, "/zoho/webhook/items", content=b"x" * 1_000_001)
    assert r.status_code == 413


def test_healthz(base_url):
    assert httpx.get(base_url + "/healthz", timeout=5).status_code == 200


def test_find_id_ignores_other_entities_ids():
    assert find_id({"item": {"item_id": "1", "vendor": {"contact_id": "2"}}}, "contact_id") == "2"
    assert find_id({"items": [{"item_id": "1"}, {"item_id": "2"}]}, "item_id") is None  # ambiguous batch
    assert extract_zoho_id("items", b"", "", {"item_id": ["42"]}) == "42"


# -- /zoho/webhook/stock: transactions that change stock -----------------------

OLED, BATTERY = "1402886000000068598", "1402886000000068601"


def adjustment(*item_ids):
    """Shape of a Zoho inventory adjustment (default entity JSON)."""
    return {"inventory_adjustment": {
        "inventory_adjustment_id": "1402886000000070001", "status": "adjusted", "adjustment_type": "quantity",
        "line_items": [{"line_item_id": f"9{n}", "item_id": i, "quantity_adjusted": -100} for n, i in enumerate(item_ids)],
    }}


def test_stock_adjustment_queues_every_item_once(base_url, queue):
    r = post(base_url, "/zoho/webhook/stock", json=adjustment(OLED, BATTERY, OLED))
    assert r.status_code == 202 and r.json()["message"] == "queued 2 item(s)"
    assert pending(queue) == [("items", OLED), ("items", BATTERY)]  # item jobs: re-read item, set stock


def test_stock_shipment_form_jsonstring(base_url, queue):
    shipment = {"shipmentorder": {"shipment_id": "5", "customer_id": "1402886000000061267",
                                  "line_items": [{"item_id": OLED, "quantity": 3}]}}
    body = urlencode({"JSONString": json.dumps(shipment)})
    r = post(base_url, "/zoho/webhook/stock", content=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 202
    assert pending(queue) == [("items", OLED)]  # the customer's contact id is not queued


def test_stock_item_id_in_query(base_url, queue):
    assert post(base_url, f"/zoho/webhook/stock?item_id={OLED}").status_code == 202
    assert pending(queue) == [("items", OLED)]


def test_stock_already_pending_item_is_not_queued_twice(base_url, queue):
    post(base_url, "/zoho/webhook/items", json={"item": {"item_id": OLED}})
    post(base_url, "/zoho/webhook/stock", json=adjustment(OLED))
    assert pending(queue) == [("items", OLED)]


def test_stock_without_items_is_400_and_logs_keys_not_values(base_url, queue, caplog):
    r = post(base_url, "/zoho/webhook/stock", json={"inventory_adjustment": {"reason": "secret-ish"}})
    assert r.status_code == 400 and r.json()["message"] == "no item_id in payload"
    assert "keys inventory_adjustment" in caplog.text and "secret-ish" not in caplog.text
    assert post(base_url, "/zoho/webhook/stock", json=adjustment("1; DROP TABLE")).status_code == 400
    assert pending(queue) == []


def test_stock_needs_the_token(base_url, queue):
    assert post(base_url, "/zoho/webhook/stock", token="wrong", json=adjustment(OLED)).status_code == 401
    assert pending(queue) == []


def test_stock_too_many_items_refused(base_url, queue):
    ids = [str(10**12 + n) for n in range(MAX_STOCK_ITEMS + 1)]
    assert post(base_url, "/zoho/webhook/stock", json=adjustment(*ids)).status_code == 400
    assert pending(queue) == []


def test_find_all_ids():
    assert find_all_ids(adjustment(OLED, BATTERY), "item_id") == [OLED, BATTERY]
    assert find_all_ids({"a": [[{"item_id": 7}]], "item_id": "7"}, "item_id") == ["7"]
    assert find_all_ids({"item_id": "abc"}, "item_id") == []
    assert extract_stock_item_ids(b"", "", {"item_id": [OLED]}) == [OLED]


def test_nginx_passes_exactly_the_receiver_paths():
    import re
    from pathlib import Path

    from zoho_odoo_sync.webhook.server import ID_FIELDS, STOCK

    conf = (Path(__file__).resolve().parents[2] / "deploy" / "nginx-zoho-webhook.conf").read_text()
    [paths] = re.findall(r"location ~ \^/zoho/webhook/\(([^)]*)\)\$", conf)
    assert set(paths.split("|")) == {*ID_FIELDS, STOCK}
