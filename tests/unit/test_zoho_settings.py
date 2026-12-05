import pytest

from zoho_odoo_sync.odoo.errors import ConfigError
from zoho_odoo_sync.settings import ZOHO_REQUIRED, load_zoho_settings

FULL = """ZOHO_CLIENT_ID=cid
ZOHO_CLIENT_SECRET=csecret
ZOHO_REFRESH_TOKEN=rtoken
ZOHO_ACCOUNTS_URL=https://accounts.zoho.eu/
ZOHO_API_DOMAIN=https://www.zohoapis.eu/
ZOHO_ORG_ID=123
"""


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in (*ZOHO_REQUIRED, "ZOHO_TIMEOUT"):
        monkeypatch.delenv(key, raising=False)


def test_loads_and_strips_slashes(tmp_path):
    env = tmp_path / ".env"
    env.write_text(FULL)
    s = load_zoho_settings(env)
    assert (s.accounts_url, s.api_domain, s.org_id, s.timeout) == (
        "https://accounts.zoho.eu", "https://www.zohoapis.eu", "123", 30.0)


def test_env_vars_override_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(FULL)
    monkeypatch.setenv("ZOHO_ORG_ID", "999")
    assert load_zoho_settings(env).org_id == "999"


def test_missing_values_listed(tmp_path):
    env = tmp_path / ".env"
    env.write_text("ZOHO_CLIENT_ID=cid\nZOHO_REFRESH_TOKEN=\n")
    with pytest.raises(ConfigError, match="ZOHO_REFRESH_TOKEN") as ei:
        load_zoho_settings(env)
    assert "ZOHO_CLIENT_ID" not in str(ei.value)


def test_repr_hides_secrets(tmp_path):
    env = tmp_path / ".env"
    env.write_text(FULL)
    text = repr(load_zoho_settings(env))
    assert "csecret" not in text and "rtoken" not in text and "cid" not in text
