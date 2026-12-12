# Zoho webhooks

Zoho calls the connector whenever an item or contact is created or edited; the
connector re-reads that record from the Zoho API and upserts it into Odoo
within seconds. Items carry their physical stock on hand into Odoo.

Stock changes (inventory adjustments, shipments, purchase receives) are not an
item edit in Zoho, so the item webhook does not fire for them. Each of those
transactions gets its own workflow rule calling `/zoho/webhook/stock`; the
connector re-syncs every item on the transaction (section 5).

```
Zoho (EU) --HTTPS 443--> router NAT --> nginx on 192.168.1.230
        --> 127.0.0.1:8765  zoho_odoo_sync serve  (receiver + worker)
        --> durable queue var/webhook_queue.sqlite3
        --> Zoho API (re-read record) --> Odoo JSON-2 (upsert on x_zoho_id)
```

- **Only three public paths:** `POST /zoho/webhook/items`, `/contacts` and `/stock`.
  Everything else on the hostname is 404. Odoo (8069) is never proxied.
- **Authentication:** Zoho does not sign webhooks, so each call must carry the
  `WEBHOOK_TOKEN` from `.env` in an `X-Webhook-Token` header (preferred) or a
  `?token=` query parameter. nginx never logs query strings.
- **The payload is not trusted:** only the record ID is taken from it (for
  `/stock`, every `item_id` in it). The worker fetches the record from the Zoho
  API, so duplicate, replayed or out-of-order webhooks are harmless.
- **Failures:** retried with backoff (30s, 1m, 2m, 4m); after 5 attempts the
  job goes to the dead-letter list. A record deleted in Zoho is dead-lettered
  at once (nothing is deleted in Odoo).

Note: the specification (section 4) says the connector makes only outbound
HTTPS connections. Webhooks need one inbound HTTPS path; this was decided on
2026-12-08 (nginx + router port forward, no third-party tunnel).

## 1. Router: NAT / port forwarding

1. Give the server a fixed LAN address: a DHCP reservation for `192.168.1.230`.
2. Add two port-forward (NAT / "virtual server") rules:

   | External port | Protocol | Internal IP | Internal port | Why |
   |---|---|---|---|---|
   | 443 | TCP | 192.168.1.230 | 443 | Zoho webhooks (HTTPS) |
   | 80  | TCP | 192.168.1.230 | 80  | Let's Encrypt certificate issue and renewal |

3. Do **not** forward anything else: not 8069 (Odoo), 5432 (Postgres),
   3306 (MySQL), 22 (SSH) or 139/445 (Samba).

Forwarding port 80 also makes nginx's existing port-80 sites reachable from the
internet (the default site in `/var/www/html`, `dev.intelligenz.ie`,
`dev2.intelligenz.ie`). If they should stay private, restrict them (for example
`allow 192.168.1.0/24; deny all;`) before opening the port.

## 2. DNS

Create an A record for a hostname, for example `zoho-hook.intelligenz.ie`,
pointing at your public IP address. If your ISP changes that address, use a
dynamic-DNS name instead. Check: `dig +short zoho-hook.intelligenz.ie`.

## 3. Install the service, certificate and nginx site

```
sudo bash deploy/install_webhook.sh zoho-hook.intelligenz.ie you@example.com
```

This installs and starts `zoho-odoo-sync-webhook.service` (runs as the project
owner, writes only to `var/`), gets a Let's Encrypt certificate, and enables
the nginx site `zoho-webhook`. The certbot timer renews the certificate.

Check from outside your network (for example on a phone using mobile data):
`https://zoho-hook.intelligenz.ie/zoho/webhook/items` should answer 403 in a
browser (GET is refused; only POST is allowed).

## 4. Zoho Inventory: workflow rules

Menu labels can differ slightly between Zoho plans. Webhooks need a plan that
includes workflow rules.

For **Items**, then again for **Contacts**:

1. Settings → Automation → **Workflow Rules** → **New Rule**.
2. Module: **Item** (or **Contact**); name: `Odoo sync - items`.
3. When: **Created or Edited**; execute on **any field update**; no criteria.
4. Action: **Webhook** → **New Webhook**:
   - URL: `https://zoho-hook.intelligenz.ie/zoho/webhook/items`
     (contacts: `.../zoho/webhook/contacts`)
   - Method: **POST**
   - Headers: `X-Webhook-Token` = the `WEBHOOK_TOKEN` value from `.env`
     (if headers aren't offered, add `?token=<WEBHOOK_TOKEN>` to the URL)
   - Body: the default payload (entity JSON). Any body containing `item_id` /
     `contact_id` works, e.g. a form parameter `item_id` = `${item.item_id}`.
5. Save, then edit an item in Zoho and watch:
   `journalctl -u zoho-odoo-sync-webhook -f`

## 5. Zoho Inventory: workflow rules for stock

Start with **Inventory Adjustments**; once that works, repeat for the other
transactions that change physical stock: **Shipments** (or Packages),
**Purchase Receives**, **Sales Return receives** (names vary by plan).

1. Settings → Automation → **Workflow Rules** → **New Rule**.
2. Module: **Inventory Adjustment**; name: `Odoo sync - stock adjustments`.
3. When: **Created or Edited**; execute on **any field update**; no criteria
   (so a draft later marked Adjusted fires too).
4. Action: **Webhook** → **New Webhook**:
   - URL: `https://zoho-hook.intelligenz.ie/zoho/webhook/stock`
   - Method: **POST**; header `X-Webhook-Token` = `WEBHOOK_TOKEN` (as for items)
   - Body: the default payload (entity JSON). It must include the line items:
     every `item_id` in it is synced. A single-item rule can instead send a
     form parameter `item_id`.
5. Save, make a small adjustment and watch `journalctl -u zoho-odoo-sync-webhook -f`:
   `webhook stock: 1 item(s) queued: <item id>`, then `items <item id> synced`.
   If Zoho's body has no item IDs, the log shows `no item_id in payload` with
   the payload's top-level keys (never its values).

Re-run `sudo bash deploy/install_webhook.sh <hostname> <email>` after pulling
changes to `deploy/` (it keeps the existing certificate).

## Running it

```
journalctl -u zoho-odoo-sync-webhook -f          # live log
.venv/bin/python -m zoho_odoo_sync queue          # counts + dead-letter jobs
.venv/bin/python -m zoho_odoo_sync queue --retry-dead   # after fixing data in Zoho
sudo systemctl restart zoho-odoo-sync-webhook     # after changing .env or YAML mappings
```

The receiver keeps accepting webhooks while Odoo is down; jobs wait in the
queue and retry. A full `sync all` is still the way to catch anything a webhook
missed (the scheduled `last_modified_time` poll from the spec is not built yet).
