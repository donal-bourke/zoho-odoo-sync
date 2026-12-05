"""res.partner access keyed on x_zoho_id."""

from __future__ import annotations

from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.records import ZohoRecordRepository

# Zoho is the source of truth: copy VAT numbers as-is rather than let base_vat
# reject the whole partner over a malformed number (decision 2026-12-05).
SKIP_VAT_CHECK = {"no_vat_validation": True}


class PartnerRepository(ZohoRecordRepository):
    def __init__(self, client: OdooClient, *, validate_vat: bool = False) -> None:
        super().__init__(
            client,
            "res.partner",
            default_fields=["id", "name", "email", "phone", "active", "x_zoho_id"],
            write_context=None if validate_vat else SKIP_VAT_CHECK,
        )
