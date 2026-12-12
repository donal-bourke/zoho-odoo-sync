# Odoo remote access (https://odoo.intelligenz.ie)

```
browser --HTTPS 443--> router NAT --> nginx on 192.168.1.230 --> 127.0.0.1:8069 Odoo
```

- **Why not port 8069:** intelligenz.ie sends HSTS with `includeSubDomains;
  preload`, so browsers use HTTPS for every `*.intelligenz.ie` name on every
  port. Odoo's 8069 speaks plain HTTP, so `odoo.intelligenz.ie:8069` always
  fails with an SSL error. nginx terminates HTTPS on 443 instead.
- **Router:** forward only TCP 80 and 443 to 192.168.1.230 (already done for
  the webhook). Do **not** forward 8069: it exposes Odoo unencrypted.
- **Access:** open to any address (decision 2026-12-12). From outside, nginx
  blocks the database manager (`/web/database/*`) and the legacy RPC endpoints
  (`/xmlrpc`, `/jsonrpc`), and rate-limits `/web/login`.

## Install

1. DNS: an A record `odoo.intelligenz.ie` -> your public IP.
   Check: `dig +short odoo.intelligenz.ie`.
2. `sudo bash deploy/install_odoo_proxy.sh odoo.intelligenz.ie you@example.com`
   (certificate, nginx site `odoo`; renewals by the certbot timer).
3. In `/etc/odoo/odoo.conf` (the script reports what is missing), then
   `sudo systemctl restart odoo`:

   ```
   proxy_mode = True          ; trust nginx's X-Forwarded-* headers
   list_db = False            ; no database list or manager
   admin_passwd = <long random master password>
   ```

   This instance has two databases (`intelligenz_dev`, `odoo`). With the list
   hidden Odoo cannot ask which one: nginx sends anyone who hasn't chosen to
   `intelligenz_dev`, the database the connector syncs into (the script's
   optional third argument changes this).
   For the other one: `https://odoo.intelligenz.ie/web/login?db=odoo`.
   Don't use `dbfilter` to pick one: it also limits which databases the
   connector can reach (it uses `intelligenz_dev` via the `X-Odoo-Database` header).
4. Remove the router's 8069 port-forward.

Check from outside (mobile data): `https://odoo.intelligenz.ie` shows the Odoo
login; `https://odoo.intelligenz.ie/web/database/manager` is 404.

Logs: `/var/log/nginx/odoo.access.log`, `/var/log/nginx/odoo.error.log`.
