"""Minimal Odoo 19 JSON-2 API client.

Every call is ``POST {base}/json/2/{model}/{method}`` with the method's named
arguments as the JSON body; record methods take their ids in ``"ids"``.
Authentication is a bearer API key; the database is chosen with the
``X-Odoo-Database`` header. Each call runs in its own server-side transaction.
XML-RPC / JSON-RPC are deliberately not supported.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx

from zoho_odoo_sync.odoo.errors import OdooAPIError
if TYPE_CHECKING:  # settings imports odoo.errors, which loads this package
    from zoho_odoo_sync.settings import Settings

Domain = list[Any]


class OdooClient:
    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self._http = httpx.Client(
            base_url=settings.odoo_url,
            timeout=settings.odoo_timeout,
            transport=transport,
            headers={
                "Authorization": f"bearer {settings.odoo_api_key}",
                "X-Odoo-Database": settings.odoo_db,
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "zoho-odoo-sync",
            },
        )

    # -- lifecycle -----------------------------------------------------------
    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> OdooClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- core ----------------------------------------------------------------
    def call(
        self,
        model: str,
        method: str,
        *,
        ids: list[int] | None = None,
        context: dict[str, Any] | None = None,
        **params: Any,
    ) -> Any:
        body: dict[str, Any] = {}
        if ids is not None:
            body["ids"] = list(ids)
        if context:
            body["context"] = context
        body.update({k: v for k, v in params.items() if v is not None})

        response = self._http.post(f"/json/2/{model}/{method}", json=body)
        if response.is_success:
            return response.json()
        raise self._error_from(response)

    @staticmethod
    def _error_from(response: httpx.Response) -> OdooAPIError:
        try:
            data = response.json()
        except ValueError:
            data = None
        if isinstance(data, dict):
            return OdooAPIError(
                response.status_code,
                str(data.get("message") or response.reason_phrase),
                name=data.get("name"),
                debug=data.get("debug"),
                body=data,
            )
        return OdooAPIError(
            response.status_code,
            response.text.strip()[:500] or response.reason_phrase,
            body=response.text,
        )

    # -- ORM helpers ---------------------------------------------------------
    def search_read(
        self,
        model: str,
        domain: Domain,
        fields: list[str] | None = None,
        *,
        limit: int | None = None,
        order: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        return self.call(
            model, "search_read", domain=domain, fields=fields, limit=limit, order=order, context=context
        )

    def search(
        self,
        model: str,
        domain: Domain,
        *,
        limit: int | None = None,
        context: dict[str, Any] | None = None,
    ) -> list[int]:
        return self.call(model, "search", domain=domain, limit=limit, context=context)

    def create(
        self, model: str, vals_list: list[dict[str, Any]], *, context: dict[str, Any] | None = None
    ) -> list[int]:
        return self.call(model, "create", vals_list=vals_list, context=context)

    def write(
        self, model: str, ids: list[int], vals: dict[str, Any], *, context: dict[str, Any] | None = None
    ) -> bool:
        return self.call(model, "write", ids=ids, vals=vals, context=context)

    def unlink(self, model: str, ids: list[int], *, context: dict[str, Any] | None = None) -> bool:
        return self.call(model, "unlink", ids=ids, context=context)

    def fields_get(self, model: str, attributes: list[str] | None = None) -> dict[str, dict[str, Any]]:
        return self.call(model, "fields_get", attributes=attributes)
