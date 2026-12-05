"""Odoo record access keyed on the x_zoho_id custom field (any model that has it)."""

from __future__ import annotations

from typing import Any

from zoho_odoo_sync.odoo.client import Domain, OdooClient
from zoho_odoo_sync.odoo.errors import DuplicateZohoId, RecordNotFound

# Include archived records in every lookup so an archived partner is reused,
# never duplicated: required for idempotent upserts.
ALL_RECORDS = {"active_test": False}


class ZohoRecordRepository:
    ZOHO_FIELD = "x_zoho_id"

    def __init__(
        self,
        client: OdooClient,
        model: str,
        *,
        default_fields: list[str] | None = None,
        write_context: dict[str, Any] | None = None,
    ) -> None:
        self.client = client
        self.MODEL = model
        self.DEFAULT_FIELDS = default_fields or ["id", "name", "active", self.ZOHO_FIELD]
        self._write_context = write_context

    # -- reads ---------------------------------------------------------------
    def search(
        self, domain: Domain, fields: list[str] | None = None, limit: int | None = None
    ) -> list[dict[str, Any]]:
        return self.client.search_read(
            self.MODEL, domain, fields or self.DEFAULT_FIELDS, limit=limit, context=ALL_RECORDS
        )

    def find_by_zoho_id(self, zoho_id: str, fields: list[str] | None = None) -> dict[str, Any] | None:
        zoho_id = self._check_zoho_id(zoho_id)
        # limit=2 is enough to detect duplicates without pulling everything.
        rows = self.search([(self.ZOHO_FIELD, "=", zoho_id)], fields, limit=2)
        if len(rows) > 1:
            ids = self.client.search(self.MODEL, [(self.ZOHO_FIELD, "=", zoho_id)], context=ALL_RECORDS)
            raise DuplicateZohoId(self.MODEL, zoho_id, ids)
        return rows[0] if rows else None

    # -- writes --------------------------------------------------------------
    def create(self, zoho_id: str, vals: dict[str, Any]) -> int:
        zoho_id = self._check_zoho_id(zoho_id)
        vals = self._check_vals(zoho_id, vals)
        existing = self.find_by_zoho_id(zoho_id, ["id"])
        if existing:
            raise DuplicateZohoId(self.MODEL, zoho_id, [existing["id"]])
        [new_id] = self.client.create(self.MODEL, [{**vals, self.ZOHO_FIELD: zoho_id}], context=self._write_context)
        return new_id

    def update(self, zoho_id: str, vals: dict[str, Any]) -> int:
        zoho_id = self._check_zoho_id(zoho_id)
        vals = self._check_vals(zoho_id, vals)
        existing = self.find_by_zoho_id(zoho_id, ["id"])
        if not existing:
            raise RecordNotFound(self.MODEL, zoho_id)
        if vals:
            self.client.write(self.MODEL, [existing["id"]], vals, context=self._write_context)
        return existing["id"]

    def upsert(self, zoho_id: str, vals: dict[str, Any]) -> tuple[int, bool]:
        """Create or update the partner for ``zoho_id``. Returns ``(id, created)``."""
        zoho_id = self._check_zoho_id(zoho_id)
        vals = self._check_vals(zoho_id, vals)
        existing = self.find_by_zoho_id(zoho_id, ["id"])
        if existing:
            if vals:
                self.client.write(self.MODEL, [existing["id"]], vals, context=self._write_context)
            return existing["id"], False
        [new_id] = self.client.create(self.MODEL, [{**vals, self.ZOHO_FIELD: zoho_id}], context=self._write_context)
        return new_id, True

    # -- validation ----------------------------------------------------------
    @staticmethod
    def _check_zoho_id(zoho_id: str) -> str:
        if not isinstance(zoho_id, str) or not zoho_id.strip():
            raise ValueError("zoho_id must be a non-empty string")
        return zoho_id.strip()

    def _check_vals(self, zoho_id: str, vals: dict[str, Any]) -> dict[str, Any]:
        vals = dict(vals)
        if self.ZOHO_FIELD in vals:
            if vals[self.ZOHO_FIELD] != zoho_id:
                raise ValueError(
                    f"vals[{self.ZOHO_FIELD!r}]={vals[self.ZOHO_FIELD]!r} conflicts with zoho_id={zoho_id!r}"
                )
            del vals[self.ZOHO_FIELD]
        return vals
