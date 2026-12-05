# Zoho to Odoo sync connector

Python service that syncs Zoho ERP to a self-hosted Odoo 19 Community instance
(localhost:8069) so Odoo can run standalone if Zoho is unavailable.

## Rules
- Zoho to Odoo only. Odoo is read-only for users until cutover.
- Odoo: JSON-2 API only (/json/2/<model>/<method>), bearer API key. Never XML-RPC.
- Every synced Odoo record carries x_zoho_id. Upserts must be idempotent.
- Secrets live in .env, never in code or git.
- Develop against the intelligenz_dev database, never production.
- Every mapping gets a pytest test. Run `pytest` before saying a task is done.
- Field mappings live in YAML config, not code.
