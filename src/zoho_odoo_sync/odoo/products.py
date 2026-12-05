"""product.template access keyed on x_zoho_id (one Zoho item = one template)."""

from __future__ import annotations

from zoho_odoo_sync.odoo.client import OdooClient
from zoho_odoo_sync.odoo.records import ZohoRecordRepository


class ProductRepository(ZohoRecordRepository):
    def __init__(self, client: OdooClient) -> None:
        super().__init__(
            client,
            "product.template",
            default_fields=["id", "name", "default_code", "list_price", "active", "x_zoho_id"],
        )
