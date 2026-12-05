"""ZohoInventoryClient against a mock transport (no network)."""

import httpx
import pytest

from zoho_odoo_sync.settings import ZohoSettings
from zoho_odoo_sync.zoho.client import ZohoAPIError, ZohoInventoryClient

SETTINGS = ZohoSettings("cid", "csecret", "rtoken", "https://accounts.zoho.eu", "https://www.zohoapis.eu", "42")


class FakeZoho:
    """Token endpoint + a paged contacts list + contact details."""

    def __init__(self, n_contacts=3, per_page=2):
        self.contacts = [{"contact_id": str(i), "contact_name": f"C{i}"} for i in range(1, n_contacts + 1)]
        self.per_page = per_page
        self.tokens_issued = 0
        self.valid_token = None
        self.requests = []
        self.fail_next = []  # queued (status, body, headers) for the next API call

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/oauth/v2/token":
            self.tokens_issued += 1
            self.valid_token = f"AT{self.tokens_issued}"
            return httpx.Response(200, json={"access_token": self.valid_token, "api_domain": SETTINGS.api_domain})
        if request.headers.get("Authorization") != f"Zoho-oauthtoken {self.valid_token}":
            return httpx.Response(401, json={"code": 57, "message": "not authorized"})
        if self.fail_next:
            status, body, headers = self.fail_next.pop(0)
            return httpx.Response(status, json=body, headers=headers)
        path = request.url.path.removeprefix("/inventory/v1/")
        if path == "contacts":
            page = int(request.url.params["page"])
            chunk = self.contacts[(page - 1) * self.per_page: page * self.per_page]
            more = page * self.per_page < len(self.contacts)
            return httpx.Response(200, json={"code": 0, "contacts": chunk, "page_context": {"has_more_page": more}})
        cid = path.split("/")[1]
        detail = next(c for c in self.contacts if c["contact_id"] == cid)
        return httpx.Response(200, json={"code": 0, "contact": {**detail, "billing_address": {}}})


@pytest.fixture
def fake():
    return FakeZoho()


@pytest.fixture
def zoho(fake):
    slept = []
    client = ZohoInventoryClient(SETTINGS, transport=httpx.MockTransport(fake), sleep=slept.append)
    client.slept = slept
    return client


def api_requests(fake):
    return [r for r in fake.requests if r.url.path != "/oauth/v2/token"]


def test_pages_through_list_and_fetches_details(zoho, fake):
    contacts = list(zoho.iter_contacts())
    assert [c["contact_id"] for c in contacts] == ["1", "2", "3"]
    assert all("billing_address" in c for c in contacts)  # detail records, not summaries
    pages = [r.url.params["page"] for r in api_requests(fake) if r.url.path.endswith("/contacts")]
    assert pages == ["1", "2"]


def test_every_call_carries_org_and_token(zoho, fake):
    list(zoho.iter_contacts())
    for r in api_requests(fake):
        assert r.url.host == "www.zohoapis.eu"
        assert r.url.params["organization_id"] == "42"
        assert r.headers["Authorization"] == "Zoho-oauthtoken AT1"
    assert fake.tokens_issued == 1  # one token reused for every call


def test_refreshes_token_after_401(zoho, fake):
    list(zoho.iter_list("contacts"))
    fake.valid_token = "rotated"  # the server no longer accepts AT1
    assert [c["contact_id"] for c in zoho.iter_list("contacts")] == ["1", "2", "3"]
    assert fake.tokens_issued == 2


def test_repeated_401_raises(zoho, fake):
    fake.fail_next = [(401, {"code": 57, "message": "no scope"}, {})] * 2
    with pytest.raises(ZohoAPIError, match="no scope"):
        zoho.get("contacts")


def test_waits_on_rate_limit(zoho, fake):
    fake.fail_next = [(429, {"code": 44, "message": "slow down"}, {"Retry-After": "7"})]
    assert zoho.get("contacts", {"page": 1})["code"] == 0
    assert zoho.slept == [7.0]


def test_gives_up_after_max_rate_limit_waits(zoho, fake):
    fake.fail_next = [(429, {"code": 44, "message": "slow down"}, {})] * 4
    with pytest.raises(ZohoAPIError, match="slow down"):
        zoho.get("contacts")
    assert zoho.slept == [60.0] * 3


def test_nonzero_code_raises(zoho, fake):
    fake.fail_next = [(200, {"code": 1002, "message": "Item does not exist"}, {})]
    with pytest.raises(ZohoAPIError) as ei:
        zoho.get("items/999")
    assert ei.value.code == 1002
