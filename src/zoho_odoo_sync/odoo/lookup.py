"""Resolve mapping lookups (e.g. a country name) to Odoo record ids, with caching."""

from __future__ import annotations

from typing import Any

from zoho_odoo_sync.odoo.client import OdooClient


class OdooLookupResolver:
    """Case-insensitive exact match (``=ilike`` without wildcards) on one field.

    Results, including misses, are cached per (model, field, value) for the
    resolver's lifetime: create one per sync run.
    """

    def __init__(self, client: OdooClient) -> None:
        self.client = client
        self._cache: dict[tuple[Any, ...], int | None] = {}

    def resolve(
        self, model: str, field: str, value: Any, domain: list[list[Any]] | None = None
    ) -> int | None:
        """``domain`` adds extra conditions, e.g. ``[["type_tax_use", "=", "sale"]]``."""
        extra = [list(d) for d in domain or []]
        key = (model, field, value, tuple(tuple(d) for d in extra))
        if key not in self._cache:
            if isinstance(value, str):
                # Escape LIKE wildcards so =ilike is an exact, case-insensitive match.
                pattern = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                match = [(field, "=ilike", pattern)]
            else:
                match = [(field, "=", value)]
            ids = self.client.search(model, match + extra, limit=1)
            self._cache[key] = ids[0] if ids else None
        return self._cache[key]
