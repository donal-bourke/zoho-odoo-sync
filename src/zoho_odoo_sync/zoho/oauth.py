"""Zoho OAuth for a Self Client: grant code -> refresh token -> access token.

Zoho runs separate data centres; a client only exists in the one its account
lives in, and the others answer ``invalid_client``. When the accounts URL is
unknown we try each in turn: a grant code is not consumed by a wrong DC.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

ACCOUNTS_URLS = (
    "https://accounts.zoho.eu",
    "https://accounts.zoho.com",
    "https://accounts.zoho.uk",
    "https://accounts.zoho.in",
    "https://accounts.zoho.com.au",
    "https://accounts.zoho.jp",
    "https://accounts.zohocloud.ca",
    "https://accounts.zoho.sa",
)


class ZohoAuthError(RuntimeError):
    pass


@dataclass(frozen=True)
class TokenGrant:
    accounts_url: str
    api_domain: str
    access_token: str
    refresh_token: str | None
    scope: str | None

    def __repr__(self) -> str:  # never leak tokens into logs
        return f"TokenGrant(accounts_url={self.accounts_url!r}, api_domain={self.api_domain!r}, scope={self.scope!r})"


def _token_request(http: httpx.Client, accounts_url: str, params: dict[str, str]) -> dict[str, Any]:
    resp = http.post(f"{accounts_url}/oauth/v2/token", data=params)
    try:
        body = resp.json()
    except ValueError:
        raise ZohoAuthError(f"{accounts_url}: HTTP {resp.status_code}, non-JSON response") from None
    if resp.status_code >= 400 and "error" not in body:
        body["error"] = f"HTTP {resp.status_code}"
    return body


def exchange_grant_code(
    http: httpx.Client,
    *,
    client_id: str,
    client_secret: str,
    code: str,
    accounts_urls: tuple[str, ...] = ACCOUNTS_URLS,
) -> TokenGrant:
    params = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
    }
    tried = []
    for url in accounts_urls:
        body = _token_request(http, url, params)
        error = body.get("error")
        if error == "invalid_client":  # wrong data centre (or wrong client id)
            tried.append(url)
            continue
        if error:
            raise ZohoAuthError(f"{url}: {error}")
        if "refresh_token" not in body:
            raise ZohoAuthError(f"{url}: no refresh_token returned (grant code already used?)")
        return TokenGrant(url, body["api_domain"], body["access_token"], body["refresh_token"], body.get("scope"))
    raise ZohoAuthError(f"invalid_client at every data centre tried: {', '.join(tried)}")


def refresh_access_token(
    http: httpx.Client, *, accounts_url: str, client_id: str, client_secret: str, refresh_token: str
) -> TokenGrant:
    body = _token_request(
        http,
        accounts_url,
        {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
        },
    )
    if body.get("error"):
        raise ZohoAuthError(f"{accounts_url}: {body['error']}")
    return TokenGrant(accounts_url, body["api_domain"], body["access_token"], None, body.get("scope"))


def list_organizations(http: httpx.Client, *, api_domain: str, access_token: str) -> list[dict[str, Any]]:
    resp = http.get(
        f"{api_domain}/inventory/v1/organizations",
        headers={"Authorization": f"Zoho-oauthtoken {access_token}"},
    )
    body = resp.json()
    if resp.status_code >= 400 or body.get("code") not in (0, None):
        raise ZohoAuthError(f"organizations: HTTP {resp.status_code} {body.get('message', '')}".strip())
    return body.get("organizations", [])
