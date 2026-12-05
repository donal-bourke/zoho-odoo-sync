"""Read-only Zoho Inventory API client (v1).

``GET {api_domain}/inventory/v1/<resource>?organization_id=...`` with header
``Authorization: Zoho-oauthtoken <access token>``. Access tokens last an hour;
one is fetched from the refresh token on first use and again after a 401.
List endpoints are paged (``page``/``per_page``, ``page_context.has_more_page``)
and return summaries; the full record (addresses, tax number...) needs the
detail endpoint, one call per record.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx

from zoho_odoo_sync.settings import ZohoSettings
from zoho_odoo_sync.zoho.oauth import refresh_access_token

PER_PAGE = 200  # Zoho's maximum


class ZohoAPIError(RuntimeError):
    def __init__(self, status_code: int, code: Any, message: str) -> None:
        super().__init__(f"Zoho HTTP {status_code} (code {code}): {message}")
        self.status_code = status_code
        self.code = code
        self.message = message


class ZohoInventoryClient:
    def __init__(
        self,
        settings: ZohoSettings,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_rate_limit_waits: int = 3,
    ) -> None:
        self.settings = settings
        self._http = httpx.Client(
            timeout=settings.timeout, transport=transport, headers={"User-Agent": "zoho-odoo-sync"}
        )
        self._base = f"{settings.api_domain}/inventory/v1"
        self._token: str | None = None
        self._sleep = sleep
        self._max_waits = max_rate_limit_waits

    def __enter__(self) -> ZohoInventoryClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _refresh(self) -> str:
        s = self.settings
        grant = refresh_access_token(
            self._http,
            accounts_url=s.accounts_url,
            client_id=s.client_id,
            client_secret=s.client_secret,
            refresh_token=s.refresh_token,
        )
        self._token = grant.access_token
        return self._token

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        query = {"organization_id": self.settings.org_id, **(params or {})}
        refreshed = False
        waits = 0
        while True:
            token = self._token or self._refresh()
            resp = self._http.get(
                f"{self._base}/{path.lstrip('/')}",
                params=query,
                headers={"Authorization": f"Zoho-oauthtoken {token}"},
            )
            if resp.status_code == 401 and not refreshed:  # access token expired
                self._token = None
                refreshed = True
                continue
            if resp.status_code == 429 and waits < self._max_waits:
                waits += 1
                self._sleep(float(resp.headers.get("Retry-After") or 60))
                continue
            try:
                body = resp.json()
            except ValueError:
                raise ZohoAPIError(resp.status_code, None, resp.text[:200]) from None
            if resp.status_code >= 400 or body.get("code", 0) != 0:
                raise ZohoAPIError(resp.status_code, body.get("code"), body.get("message", ""))
            return body

    def iter_list(self, resource: str, key: str | None = None, **params: Any) -> Iterator[dict[str, Any]]:
        """Yield every summary record from a paged list endpoint."""
        key = key or resource
        page = 1
        while True:
            body = self.get(resource, {**params, "page": page, "per_page": PER_PAGE})
            yield from body.get(key, [])
            if not body.get("page_context", {}).get("has_more_page"):
                return
            page += 1

    def get_detail(self, resource: str, record_id: str, key: str) -> dict[str, Any]:
        return self.get(f"{resource}/{record_id}")[key]

    def iter_contacts(self) -> Iterator[dict[str, Any]]:
        for summary in self.iter_list("contacts"):
            yield self.get_detail("contacts", summary["contact_id"], "contact")

    def iter_items(self) -> Iterator[dict[str, Any]]:
        for summary in self.iter_list("items"):
            yield self.get_detail("items", summary["item_id"], "item")
