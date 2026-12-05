"""One-off: turn the Self Client grant code in .env into a refresh token.

Reads ZOHO_CLIENT_ID, ZOHO_CLIENT_SECRET and ZOHO_GRANT_CODE from .env, then
writes ZOHO_ACCOUNTS_URL, ZOHO_API_DOMAIN, ZOHO_REFRESH_TOKEN and (if there is
exactly one organisation) ZOHO_ORG_ID back to .env and clears the used grant
code. Prints no secrets.

    .venv/bin/python scripts/zoho_auth.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values, set_key

from zoho_odoo_sync.zoho.oauth import ZohoAuthError, exchange_grant_code, list_organizations

ENV = Path(__file__).resolve().parent.parent / ".env"


def put(key: str, value: str) -> None:
    set_key(str(ENV), key, value, quote_mode="never")


def main() -> int:
    env = dotenv_values(ENV)
    missing = [k for k in ("ZOHO_CLIENT_ID", "ZOHO_CLIENT_SECRET", "ZOHO_GRANT_CODE") if not env.get(k)]
    if missing:
        print(f"Fill in {', '.join(missing)} in {ENV} first.", file=sys.stderr)
        return 2
    accounts = (env["ZOHO_ACCOUNTS_URL"],) if env.get("ZOHO_ACCOUNTS_URL") else None

    with httpx.Client(timeout=30) as http:
        try:
            kwargs = {"accounts_urls": accounts} if accounts else {}
            grant = exchange_grant_code(
                http,
                client_id=env["ZOHO_CLIENT_ID"],
                client_secret=env["ZOHO_CLIENT_SECRET"],
                code=env["ZOHO_GRANT_CODE"],
                **kwargs,
            )
        except ZohoAuthError as exc:
            print(f"Token exchange failed: {exc}", file=sys.stderr)
            return 1

        put("ZOHO_ACCOUNTS_URL", grant.accounts_url)
        put("ZOHO_API_DOMAIN", grant.api_domain)
        put("ZOHO_REFRESH_TOKEN", grant.refresh_token or "")
        put("ZOHO_GRANT_CODE", "")  # single-use; now spent
        os.chmod(ENV, 0o600)
        print(f"Refresh token saved. Data centre: {grant.accounts_url}; API: {grant.api_domain}; scope: {grant.scope}")

        try:
            orgs = list_organizations(http, api_domain=grant.api_domain, access_token=grant.access_token)
        except ZohoAuthError as exc:
            print(f"Could not list organisations: {exc}", file=sys.stderr)
            return 1

    for org in orgs:
        print(f"  org {org.get('organization_id')}: {org.get('name')} ({org.get('currency_code')})")
    if len(orgs) == 1:
        put("ZOHO_ORG_ID", str(orgs[0]["organization_id"]))
        print("ZOHO_ORG_ID saved.")
    else:
        print("Set ZOHO_ORG_ID in .env to the organisation to sync.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
