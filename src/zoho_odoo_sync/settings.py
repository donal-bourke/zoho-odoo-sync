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
