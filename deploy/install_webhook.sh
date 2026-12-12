#!/bin/bash
# Install the Zoho webhook endpoint: systemd service, Let's Encrypt certificate, nginx site.
#
#   sudo bash deploy/install_webhook.sh <public-hostname> <letsencrypt-email>
#
# Before running: the hostname's DNS A record points at your public IP, and the
# router forwards TCP 80 and 443 to this server (see docs/webhooks.md).
# Safe to re-run: every step checks or overwrites its own files only.
set -euo pipefail
trap 'echo "install_webhook.sh: failed at line $LINENO: $BASH_COMMAND" >&2' ERR

DOMAIN="${1:?usage: sudo bash deploy/install_webhook.sh <public-hostname> <letsencrypt-email>}"
EMAIL="${2:?usage: sudo bash deploy/install_webhook.sh <public-hostname> <letsencrypt-email>}"
[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }
[[ "$DOMAIN" =~ ^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] || { echo "Not a hostname: $DOMAIN" >&2; exit 1; }

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
RUN_USER="$(stat -c %U "$PROJECT")"
env_value() {  # value of $1 in .env, empty if absent (grep finding nothing must not trip set -e)
    { grep -E "^$1=" "$PROJECT/.env" || true; } | tail -n 1 | cut -d= -f2- | tr -d '[:space:]'
}
[[ -f "$PROJECT/.env" ]] || { echo "No $PROJECT/.env" >&2; exit 1; }
DB="$(env_value ODOO_DB)"
PORT="$(env_value WEBHOOK_PORT)"
PORT="${PORT:-8765}"
[[ -n "$DB" ]] || { echo "ODOO_DB missing in $PROJECT/.env" >&2; exit 1; }
TOKEN_LEN="$(env_value WEBHOOK_TOKEN | tr -d '\n' | wc -c)"
(( TOKEN_LEN >= 32 )) || { echo "WEBHOOK_TOKEN missing or too short in $PROJECT/.env" >&2; exit 1; }
SITE=/etc/nginx/sites-available/zoho-webhook
UNIT=/etc/systemd/system/zoho-odoo-sync-webhook.service

echo "== 1/4 systemd service (user $RUN_USER, database $DB, port $PORT)"
install -d -o "$RUN_USER" -g "$RUN_USER" "$PROJECT/var"
sed -e "s|@USER@|$RUN_USER|g" -e "s|@PROJECT@|$PROJECT|g" -e "s|@DB@|$DB|g" \
    "$PROJECT/deploy/zoho-odoo-sync-webhook.service" > "$UNIT"
systemctl daemon-reload
systemctl enable --now zoho-odoo-sync-webhook.service
systemctl restart zoho-odoo-sync-webhook.service
for _ in $(seq 1 20); do curl -sf "http://127.0.0.1:$PORT/healthz" >/dev/null && break; sleep 0.5; done
curl -sf "http://127.0.0.1:$PORT/healthz" >/dev/null || { echo "Service not answering: journalctl -u zoho-odoo-sync-webhook -n 50" >&2; exit 1; }

render() {  # $1 = with or without the HTTPS block
    if [[ "$1" == full ]]; then
        sed -e "s|@DOMAIN@|$DOMAIN|g" -e "s|@PORT@|$PORT|g" "$PROJECT/deploy/nginx-zoho-webhook.conf"
    else
        sed -e "s|@DOMAIN@|$DOMAIN|g" -e "s|@PORT@|$PORT|g" -e '/@HTTPS_START@/,/@HTTPS_END@/d' \
            "$PROJECT/deploy/nginx-zoho-webhook.conf"
    fi
}

echo "== 2/4 nginx: HTTP-only site for the certificate challenge"
install -d /var/www/letsencrypt
if [[ ! -f "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]]; then
    render http > "$SITE"
    ln -sf "$SITE" /etc/nginx/sites-enabled/zoho-webhook
    nginx -t
    systemctl reload nginx

    echo "== 3/4 Let's Encrypt certificate for $DOMAIN"
    certbot certonly --webroot -w /var/www/letsencrypt -d "$DOMAIN" \
        --email "$EMAIL" --agree-tos --non-interactive \
        --deploy-hook "systemctl reload nginx"
else
    echo "== 3/4 certificate for $DOMAIN already present"
fi

echo "== 4/4 nginx: full site (HTTPS webhook paths only)"
render full > "$SITE"
ln -sf "$SITE" /etc/nginx/sites-enabled/zoho-webhook
nginx -t
systemctl reload nginx

echo
echo "Done. Webhook URLs for Zoho:"
echo "  https://$DOMAIN/zoho/webhook/items"
echo "  https://$DOMAIN/zoho/webhook/contacts"
echo "  https://$DOMAIN/zoho/webhook/stock   (inventory adjustments, shipments, receives...)"
echo "Header: X-Webhook-Token = the WEBHOOK_TOKEN value in $PROJECT/.env"
echo "Logs:   journalctl -u zoho-odoo-sync-webhook -f"
