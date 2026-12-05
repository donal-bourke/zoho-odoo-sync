# Zoho to Odoo Community Sync Connector: Specification

Dec 3, 2026 · @Donal

## 1. Purpose and scope

Build a connector that keeps a self-hosted Odoo 19 Community instance continuously in step with Zoho ERP, so that Odoo can take over as the live system, fully air gapped, if Zoho becomes unavailable or is withdrawn. Zoho stays the primary system in normal operation. Odoo is a warm standby that holds a complete, current copy of operational and financial master data and open transactions.

Out of scope: payroll, Zoho-only apps (e.g. Analytics, Desk), and historic data older than the agreed cutover window (archived as read-only exports instead).

## 2. Architecture

&#91;embedded content: connector architecture · Zoho to Odoo, one direction\]

Zoho is the system of record for every entity until cutover. The connector is the only component that talks to the internet, so blocking its outbound route leaves Odoo fully self-contained.

## 3. Data scope

| Entity | Zoho source | Odoo model | Sync |
| --- | --- | --- | --- |
| Customers, suppliers, contacts | Contacts | res.partner | Near real time |
| Items, price lists, UoM | Items | product.template / product.product | Near real time |
| Chart of accounts, taxes (Irish VAT) | Settings | account.account / account.tax | Daily + on change |
| Sales orders, invoices, credit notes | Sales | sale.order / account.move | Near real time |
| Purchase orders, bills | Purchases | purchase.order / account.move | Near real time |
| Payments, bank transactions | Banking | account.payment / account.bank.statement.line | Hourly |
| Stock levels, warehouses | Inventory | stock.quant / stock.warehouse | Hourly |
| Attachments (PDF invoices, POs) | Documents | ir.attachment | Nightly |

Every synced record carries the Zoho ID in an `x_zoho_id` field on the Odoo side, plus a `last_synced_at` timestamp and a payload hash. Field mapping lives in versioned YAML config, not code, so it can be reviewed and changed under change control.

## 4. Interfaces

- **Zoho ERP (source):** [REST API v3](https://www.zoho.com/erp/api/v3/introduction/), OAuth 2.0 server-based app with a long-lived refresh token, EU data centre endpoints, `organization_id` on every call. Change capture by Zoho workflow webhooks, with a scheduled poll on `last_modified_time` as the safety net for missed events. The connector must throttle to Zoho's per-minute and daily plan limits (Books-family APIs run at 100 requests a minute per org; confirm the Zoho ERP figures for our plan).
- **Odoo 19 Community (target):** External JSON-2 API (`/json/2/<model>/<method>`), bearer API key bound to a dedicated integration user with least-privilege access rights. No use of the deprecated XML-RPC/JSON-RPC endpoints.
- **Connector service:** small Python service (container) on the same on-prem network as Odoo, with its own Postgres state store for the queue, ID map, sync log and dead-letter records. Only outbound HTTPS to Zoho; Odoo is never exposed to the internet.

## 5. Sync behaviour

- **One direction in normal running:** Zoho to Odoo only. Odoo is read-only for business users until cutover, which removes conflict handling from day-to-day operation.
- **Idempotent upserts:** every write is keyed on `x_zoho_id`; replays and duplicate webhooks produce no duplicates.
- **Ordering:** parents before children (partner and product before order, order before invoice, invoice before payment). Records with missing parents wait in the queue and retry.
- **Failures:** exponential backoff on 429 and 5xx; after 5 attempts the record goes to a dead-letter queue with an alert.
- **Reconciliation:** nightly job compares record counts, open AR/AP balances, trial balance totals and stock quantities between the two systems, and emails an exceptions report. Any break above an agreed tolerance blocks the "ready for cutover" status.

## 6. Air gap and failover

Cutover is a documented, rehearsed procedure that takes Odoo live in under 4 hours (target to confirm):

1. Declare the trigger: Zoho outage beyond the agreed threshold, account suspension, or a planned exit.
2. Run a final sync if Zoho is still reachable; otherwise record the last good sync time from the state store.
3. Stop the connector and block its outbound route at the firewall. Odoo now runs with no external dependency.
4. Switch Odoo users from read-only to their normal operational groups.
5. Re-key any transactions entered in Zoho after the last good sync, using the gap report.
6. Sign off opening balances against the last reconciliation report.

Failback to Zoho, if wanted, is a separate one-off migration, not reverse sync. Odoo must run standalone with local backups (daily Postgres dumps plus filestore, encrypted, kept offline) and local document numbering sequences that continue from Zoho's last numbers.

## 7. Security and non-functional requirements

- Secrets (Zoho refresh token, Odoo API key) held in a local vault or encrypted env file, rotated every 90 days; Odoo keys created with an expiry date.
- TLS on all hops; Odoo behind a reverse proxy, database manager disabled, master password set.
- Full audit log of every sync action (record, direction, before/after hash, outcome), retained for 6 years to support Revenue and ISO 27001 evidence.
- GDPR: same personal data scope as Zoho, data stays in Ireland/EU, connector covered in the ROPA.
- Sync latency under 5 minutes for near-real-time entities; recovery point objective no worse than the last successful sync.
- Connector validated and under change control as a QMS-relevant tool (documented requirements, test evidence, version tags).

## 8. Delivery and acceptance

1. **Foundation:** Odoo 19 Community install, Irish localisation, integration user, connector skeleton, ID map.
2. **Master data:** partners, products, accounts and taxes, with initial bulk load and reconciliation.
3. **Transactions:** sales, purchases, invoices, payments, stock, attachments.
4. **Failover readiness:** runbook, monitoring and alerts, a full cutover rehearsal on a cloned Odoo instance.

Accepted when: 30 consecutive days of nightly reconciliation within tolerance; a timed cutover rehearsal meets the target with opening balances signed off; and a dead-letter rate below 0.1% of records.

**Open questions:** Zoho ERP or Zoho Books plus Inventory, and which plan (sets API limits); acceptable cutover time; who signs off the cutover trigger.
