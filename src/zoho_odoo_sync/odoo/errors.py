"""Exceptions raised by the Odoo client layer."""

from __future__ import annotations

from typing import Any


class OdooError(Exception):
    """Base class for all Odoo-related errors."""


class ConfigError(OdooError):
    """Settings are missing or invalid."""


class OdooAPIError(OdooError):
    """The JSON-2 endpoint returned a non-2xx response.

    Odoo's JSON-2 error body looks like
    ``{"name": ..., "message": ..., "arguments": [...], "context": {...}, "debug": "..."}``.
    """

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        name: str | None = None,
        debug: str | None = None,
        body: Any = None,
    ) -> None:
        self.status_code = status_code
        self.name = name
        self.message = message
        self.debug = debug
        self.body = body
        label = f"{name}: " if name else ""
        super().__init__(f"HTTP {status_code} {label}{message}")


class RecordNotFound(OdooError):
    """No record matched the given Zoho id."""

    def __init__(self, model: str, zoho_id: str) -> None:
        self.model = model
        self.zoho_id = zoho_id
        super().__init__(f"No {model} record with x_zoho_id={zoho_id!r}")


class DuplicateZohoId(OdooError):
    """More than one record (or an unexpected existing record) carries this Zoho id."""

    def __init__(self, model: str, zoho_id: str, ids: list[int]) -> None:
        self.model = model
        self.zoho_id = zoho_id
        self.ids = ids
        super().__init__(f"{model} records {ids} already carry x_zoho_id={zoho_id!r}")
