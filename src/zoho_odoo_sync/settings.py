"""Load runtime settings from .env (with real environment variables taking precedence)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

from zoho_odoo_sync.odoo.errors import ConfigError

REQUIRED = ("ODOO_URL", "ODOO_DB", "ODOO_API_KEY")


@dataclass(frozen=True)
class Settings:
    odoo_url: str
    odoo_db: str
    odoo_api_key: str
    odoo_timeout: float = 30.0

    def __repr__(self) -> str:
        return (
            f"Settings(odoo_url={self.odoo_url!r}, odoo_db={self.odoo_db!r}, "
            f"odoo_api_key='***', odoo_timeout={self.odoo_timeout!r})"
        )

    __str__ = __repr__


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    """Build Settings from ``env_file`` overlaid with ``os.environ``.

    Pass ``env_file=None`` to read the process environment only.
    """
    values: dict[str, str] = {}
    if env_file is not None and Path(env_file).is_file():
        values.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    values.update({k: v for k, v in os.environ.items() if k.startswith("ODOO_")})

    missing = [k for k in REQUIRED if not values.get(k, "").strip()]
    if missing:
        raise ConfigError(f"Missing required settings: {', '.join(missing)}")

    timeout_raw = values.get("ODOO_TIMEOUT", "").strip() or "30"
    try:
        timeout = float(timeout_raw)
    except ValueError as exc:
        raise ConfigError(f"ODOO_TIMEOUT must be a number, got {timeout_raw!r}") from exc

    return Settings(
        odoo_url=values["ODOO_URL"].strip().rstrip("/"),
        odoo_db=values["ODOO_DB"].strip(),
        odoo_api_key=values["ODOO_API_KEY"].strip(),
        odoo_timeout=timeout,
    )


ZOHO_REQUIRED = (
    "ZOHO_CLIENT_ID",
    "ZOHO_CLIENT_SECRET",
    "ZOHO_REFRESH_TOKEN",
    "ZOHO_ACCOUNTS_URL",
    "ZOHO_API_DOMAIN",
    "ZOHO_ORG_ID",
)


@dataclass(frozen=True)
class ZohoSettings:
    client_id: str
    client_secret: str
    refresh_token: str
    accounts_url: str
    api_domain: str
    org_id: str
    timeout: float = 30.0

    def __repr__(self) -> str:
        return (
            f"ZohoSettings(accounts_url={self.accounts_url!r}, api_domain={self.api_domain!r}, "
            f"org_id={self.org_id!r}, client_id='***', client_secret='***', refresh_token='***')"
        )

    __str__ = __repr__


def load_zoho_settings(env_file: str | Path | None = ".env") -> ZohoSettings:
    """Zoho Self Client settings; run scripts/zoho_auth.py once to fill them in."""
    values: dict[str, str] = {}
    if env_file is not None and Path(env_file).is_file():
        values.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    values.update({k: v for k, v in os.environ.items() if k.startswith("ZOHO_")})

    missing = [k for k in ZOHO_REQUIRED if not values.get(k, "").strip()]
    if missing:
        raise ConfigError(
            f"Missing Zoho settings: {', '.join(missing)} (run scripts/zoho_auth.py with a grant code)"
        )
    timeout_raw = values.get("ZOHO_TIMEOUT", "").strip() or "30"
    try:
        timeout = float(timeout_raw)
    except ValueError as exc:
        raise ConfigError(f"ZOHO_TIMEOUT must be a number, got {timeout_raw!r}") from exc
    v = {k: values[k].strip() for k in ZOHO_REQUIRED}
    return ZohoSettings(
        client_id=v["ZOHO_CLIENT_ID"],
        client_secret=v["ZOHO_CLIENT_SECRET"],
        refresh_token=v["ZOHO_REFRESH_TOKEN"],
        accounts_url=v["ZOHO_ACCOUNTS_URL"].rstrip("/"),
        api_domain=v["ZOHO_API_DOMAIN"].rstrip("/"),
        org_id=v["ZOHO_ORG_ID"],
        timeout=timeout,
    )


MIN_TOKEN_LENGTH = 32


@dataclass(frozen=True)
class WebhookSettings:
    token: str
    host: str = "127.0.0.1"
    port: int = 8765
    queue_path: Path = Path("var/webhook_queue.sqlite3")

    def __repr__(self) -> str:
        return f"WebhookSettings(host={self.host!r}, port={self.port!r}, queue_path={str(self.queue_path)!r}, token='***')"

    __str__ = __repr__


def load_webhook_settings(
    env_file: str | Path | None = ".env", *, root: Path | None = None, require_token: bool = True
) -> WebhookSettings:
    """Webhook receiver settings. WEBHOOK_TOKEN is required; the rest have defaults.

    A relative WEBHOOK_QUEUE is resolved against ``root`` (the project folder).
    ``require_token=False`` is for tools that only read the queue.
    """
    values: dict[str, str] = {}
    if env_file is not None and Path(env_file).is_file():
        values.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    values.update({k: v for k, v in os.environ.items() if k.startswith("WEBHOOK_")})

    token = values.get("WEBHOOK_TOKEN", "").strip()
    if require_token and len(token) < MIN_TOKEN_LENGTH:
        raise ConfigError(
            f"WEBHOOK_TOKEN must be set to a random string of at least {MIN_TOKEN_LENGTH} characters "
            "(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
        )
    port_raw = values.get("WEBHOOK_PORT", "").strip() or "8765"
    try:
        port = int(port_raw)
    except ValueError as exc:
        raise ConfigError(f"WEBHOOK_PORT must be a number, got {port_raw!r}") from exc
    queue_path = Path(values.get("WEBHOOK_QUEUE", "").strip() or "var/webhook_queue.sqlite3")
    if not queue_path.is_absolute() and root is not None:
        queue_path = root / queue_path
    return WebhookSettings(
        token=token,
        host=values.get("WEBHOOK_HOST", "").strip() or "127.0.0.1",
        port=port,
        queue_path=queue_path,
    )
