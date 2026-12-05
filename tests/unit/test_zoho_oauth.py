"""Zoho OAuth helpers against a mock transport (no network)."""

import httpx
import pytest

from zoho_odoo_sync.zoho.oauth import (
    ZohoAuthError,
    exchange_grant_code,
    list_organizations,
    refresh_access_token,
)

EU = "https://accounts.zoho.eu"
COM = "https://accounts.zoho.com"
OK = {"access_token": "AT", "refresh_token": "RT", "api_domain": "https://www.zohoapis.eu", "scope": "s"}


def client(handler):
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    return httpx.Client(transport=httpx.MockTransport(wrapped)), seen


def test_exchange_tries_data_centres_until_one_knows_the_client():
    http, seen = client(
        lambda r: httpx.Response(200, json=OK if r.url.host == "accounts.zoho.com" else {"error": "invalid_client"})
    )
    grant = exchange_grant_code(http, client_id="C", client_secret="S", code="G", accounts_urls=(EU, COM))
    assert (grant.accounts_url, grant.api_domain, grant.refresh_token) == (COM, OK["api_domain"], "RT")
    assert [r.url.host for r in seen] == ["accounts.zoho.eu", "accounts.zoho.com"]
    form = dict(httpx.QueryParams(seen[0].content.decode()))
    assert form == {"grant_type": "authorization_code", "client_id": "C", "client_secret": "S", "code": "G"}


def test_exchange_stops_on_other_errors():
    http, seen = client(lambda r: httpx.Response(200, json={"error": "invalid_code"}))
    with pytest.raises(ZohoAuthError, match="invalid_code"):
        exchange_grant_code(http, client_id="C", client_secret="S", code="G", accounts_urls=(EU, COM))
    assert len(seen) == 1


def test_exchange_invalid_client_everywhere():
    http, _ = client(lambda r: httpx.Response(200, json={"error": "invalid_client"}))
    with pytest.raises(ZohoAuthError, match="every data centre"):
        exchange_grant_code(http, client_id="C", client_secret="S", code="G", accounts_urls=(EU, COM))


def test_exchange_without_refresh_token_fails():
    http, _ = client(lambda r: httpx.Response(200, json={k: v for k, v in OK.items() if k != "refresh_token"}))
    with pytest.raises(ZohoAuthError, match="refresh_token"):
        exchange_grant_code(http, client_id="C", client_secret="S", code="G", accounts_urls=(EU,))


def test_grant_repr_hides_tokens():
    http, _ = client(lambda r: httpx.Response(200, json=OK))
    grant = exchange_grant_code(http, client_id="C", client_secret="S", code="G", accounts_urls=(EU,))
    assert "AT" not in repr(grant) and "RT" not in repr(grant)


def test_refresh_access_token():
    http, seen = client(lambda r: httpx.Response(200, json={k: v for k, v in OK.items() if k != "refresh_token"}))
    grant = refresh_access_token(http, accounts_url=EU, client_id="C", client_secret="S", refresh_token="RT")
    assert grant.access_token == "AT"
    assert dict(httpx.QueryParams(seen[0].content.decode()))["grant_type"] == "refresh_token"


def test_list_organizations_sends_zoho_auth_header():
    orgs = [{"organization_id": "123", "name": "Trial"}]
    http, seen = client(lambda r: httpx.Response(200, json={"code": 0, "organizations": orgs}))
    assert list_organizations(http, api_domain="https://www.zohoapis.eu", access_token="AT") == orgs
    assert str(seen[0].url) == "https://www.zohoapis.eu/inventory/v1/organizations"
    assert seen[0].headers["Authorization"] == "Zoho-oauthtoken AT"


def test_list_organizations_error():
    http, _ = client(lambda r: httpx.Response(401, json={"code": 57, "message": "not authorized"}))
    with pytest.raises(ZohoAuthError, match="not authorized"):
        list_organizations(http, api_domain="https://www.zohoapis.eu", access_token="AT")
