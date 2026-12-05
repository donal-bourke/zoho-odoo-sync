import json

import httpx
import pytest

from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.errors import OdooAPIError
from zoho_odoo_sync.settings import Settings

SETTINGS = Settings(odoo_url="http://odoo.test", odoo_db="intelligenz_dev", odoo_api_key="k3y")


class Recorder:
    """MockTransport handler that records requests and replies with a canned response."""

    def __init__(self, response: httpx.Response | None = None):
        self.requests: list[httpx.Request] = []
        self.response = response or httpx.Response(200, json=True)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.response

    @property
    def last(self) -> httpx.Request:
        return self.requests[-1]

    @property
    def last_body(self) -> dict:
        return json.loads(self.last.content)


@pytest.fixture
def rec():
    return Recorder()


@pytest.fixture
def client(rec):
    with OdooClient(SETTINGS, transport=httpx.MockTransport(rec)) as c:
        yield c


def test_headers_and_url(client, rec):
    rec.response = httpx.Response(200, json=[])
    client.search_read("res.partner", [("x_zoho_id", "=", "Z1")], ["name"])
    req = rec.last
    assert req.method == "POST"
    assert str(req.url) == "http://odoo.test/json/2/res.partner/search_read"
    assert req.headers["Authorization"] == "bearer k3y"
    assert req.headers["X-Odoo-Database"] == "intelligenz_dev"
    assert req.headers["Content-Type"].startswith("application/json")


def test_search_read_body_omits_unset(client, rec):
    rec.response = httpx.Response(200, json=[{"id": 1}])
    out = client.search_read("res.partner", [], ["name"], limit=5, context={"active_test": False})
    assert out == [{"id": 1}]
    assert rec.last_body == {
        "domain": [],
        "fields": ["name"],
        "limit": 5,
        "context": {"active_test": False},
    }


def test_create_body(client, rec):
    rec.response = httpx.Response(200, json=[42])
    assert client.create("res.partner", [{"name": "A"}]) == [42]
    assert rec.last.url.path == "/json/2/res.partner/create"
    assert rec.last_body == {"vals_list": [{"name": "A"}]}


def test_write_body(client, rec):
    assert client.write("res.partner", [7], {"name": "B"}) is True
    assert rec.last.url.path == "/json/2/res.partner/write"
    assert rec.last_body == {"ids": [7], "vals": {"name": "B"}}


def test_unlink_and_search(client, rec):
    client.unlink("res.partner", [1, 2])
    assert rec.last_body == {"ids": [1, 2]}
    rec.response = httpx.Response(200, json=[3])
    assert client.search("res.partner", [("id", ">", 0)], limit=1) == [3]
    assert rec.last_body == {"domain": [["id", ">", 0]], "limit": 1}


def test_odoo_error_body(client, rec):
    rec.response = httpx.Response(
        403,
        json={
            "name": "odoo.exceptions.AccessError",
            "message": "You are not allowed",
            "arguments": ["You are not allowed"],
            "context": {},
            "debug": "Traceback ...",
        },
    )
    with pytest.raises(OdooAPIError) as ei:
        client.write("res.partner", [1], {"name": "x"})
    err = ei.value
    assert err.status_code == 403
    assert err.name == "odoo.exceptions.AccessError"
    assert err.message == "You are not allowed"
    assert err.debug == "Traceback ..."


def test_non_json_error(client, rec):
    rec.response = httpx.Response(502, text="Bad Gateway from proxy")
    with pytest.raises(OdooAPIError) as ei:
        client.fields_get("res.partner")
    assert ei.value.status_code == 502
    assert "Bad Gateway" in ei.value.message
    assert ei.value.name is None
