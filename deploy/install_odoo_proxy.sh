#!/bin/bash
# Serve the Odoo web client at https://<hostname> through nginx (Let's Encrypt certificate).
#
#   sudo bash deploy/install_odoo_proxy.sh <public-hostname> <letsencrypt-email> [default-database]
#
# default-database (default: intelligenz_dev) is where a visitor who hasn't chosen a database lands.
# Before running: the hostname's DNS A record points at your public IP, and the
# router forwards TCP 80 and 443 to this server (not 8069; see docs/odoo-remote-access.md).
# Changes only nginx and the certificate; /etc/odoo/odoo.conf is checked, never edited.
# Safe to re-run: every step checks or overwrites its own files only.
set -euo pipefail
trap 'echo "install_odoo_proxy.sh: failed at line $LINENO: $BASH_COMMAND" >&2' ERR

DOMAIN="${1:?usage: sudo bash deploy/install_odoo_proxy.sh <public-hostname> <letsencrypt-email>}"
EMAIL="${2:?usage: sudo bash deploy/install_odoo_proxy.sh <public-hostname> <letsencrypt-email>}"
DEFAULT_DB="${3:-intelligenz_dev}"
[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }
[[ "$DEFAULT_DB" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "Not a database name: $DEFAULT_DB" >&2; exit 1; }
[[ "$DOMAIN" =~ ^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] || { echo "Not a hostname: $DOMAIN" >&2; exit 1; }

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
ODOO_CONF=/etc/odoo/odoo.conf
ODOO_PORT=8069
SITE=/etc/nginx/sites-available/odoo

conf_value() {  # value of option $1 in odoo.conf, empty if absent
    { grep -E "^\s*$1\s*=" "$ODOO_CONF" 2>/dev/null || true; } | tail -n 1 | cut -d= -f2- | tr -d '[:space:]'
}
port="$(conf_value http_port)"; [[ -z "$port" ]] && port="$(conf_value xmlrpc_port)"
ODOO_PORT="${port:-$ODOO_PORT}"

echo "== 1/4 Odoo answers on 127.0.0.1:$ODOO_PORT"
curl -s -o /dev/null --max-time 10 "http://127.0.0.1:$ODOO_PORT/web/login" \
    || { echo "Odoo is not answering on 127.0.0.1:$ODOO_PORT" >&2; exit 1; }

render() {  # $1 = full, or http (without the HTTPS block)
    if [[ "$1" == full ]]; then
        sed -e "s|@DOMAIN@|$DOMAIN|g" -e "s|@ODOO_PORT@|$ODOO_PORT|g" -e "s|@DEFAULT_DB@|$DEFAULT_DB|g" \
            "$PROJECT/deploy/nginx-odoo.conf"
    else
        sed -e "s|@DOMAIN@|$DOMAIN|g" -e "s|@ODOO_PORT@|$ODOO_PORT|g" -e "s|@DEFAULT_DB@|$DEFAULT_DB|g" \
            -e '/@HTTPS_START@/,/@HTTPS_END@/d' \
            "$PROJECT/deploy/nginx-odoo.conf"
    fi
}

echo "== 2/4 nginx: HTTP-only site for the certificate challenge"
install -d /var/www/letsencrypt
if [[ ! -f "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]]; then
    render http > "$SITE"
    ln -sf "$SITE" /etc/nginx/sites-enabled/odoo
    nginx -t
    systemctl reload nginx

    echo "== 3/4 Let's Encrypt certificate for $DOMAIN"
    certbot certonly --webroot -w /var/www/letsencrypt -d "$DOMAIN" \
        --email "$EMAIL" --agree-tos --non-interactive \
        --deploy-hook "systemctl reload nginx"
else
    echo "== 3/4 certificate for $DOMAIN already present"
fi

echo "== 4/4 nginx: full site (HTTPS)"
render full > "$SITE"
ln -sf "$SITE" /etc/nginx/sites-enabled/odoo
nginx -t
before="$(pgrep -f 'nginx: worker process' | sort | tr '\n' ' ')"
systemctl reload nginx
sleep 2  # a reload that nginx rejects still "succeeds" but keeps the old workers and config
if [[ "$(pgrep -f 'nginx: worker process' | sort | tr '\n' ' ')" == "$before" ]]; then
    echo "nginx kept its old configuration; the reason is in /var/log/nginx/error.log:" >&2
    tail -n 3 /var/log/nginx/error.log >&2
    exit 1
fi

echo
echo "Done: https://$DOMAIN  (lands on database $DEFAULT_DB; others: https://$DOMAIN/web/login?db=<name>)"
echo
echo "Odoo settings in $ODOO_CONF (edit, then: sudo systemctl restart odoo):"
warn=0
if [[ "$(conf_value proxy_mode | tr '[:upper:]' '[:lower:]')" != "true" ]]; then
    echo "  ADD     proxy_mode = True      (trust nginx's X-Forwarded-* headers: correct https links, real client IPs)"
    warn=1
else
    echo "  ok      proxy_mode = True"
fi
if [[ "$(conf_value list_db | tr '[:upper:]' '[:lower:]')" != "false" ]]; then
    echo "  ADD     list_db = False        (hide the database list and manager; nginx also blocks it from outside)"
    warn=1
else
    echo "  ok      list_db = False"
fi
admin="$(conf_value admin_passwd)"
if [[ -z "$admin" || "$admin" == "admin" ]]; then
    echo "  SET     admin_passwd = <long random master password>   (currently default or unset)"
    warn=1
else
    echo "  ok      admin_passwd is set"
fi
(( warn )) && echo "  Then: sudo systemctl restart odoo"
echo
echo "Remove the router's 8069 port-forward: only 80 and 443 should be forwarded."
