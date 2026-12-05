import pytest

from zoho_odoo_sync.odoo.errors import ConfigError
from zoho_odoo_sync.settings import load_settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ("ODOO_URL", "ODOO_DB", "ODOO_API_KEY", "ODOO_TIMEOUT"):
        monkeypatch.delenv(key, raising=False)


def write_env(tmp_path, text):
    path = tmp_path / ".env"
    path.write_text(text)
    return path


def test_loads_from_env_file(tmp_path):
    path = write_env(
        tmp_path,
        "ODOO_URL=http://localhost:8069/\nODOO_DB=intelligenz_dev\nODOO_API_KEY=secret\nODOO_TIMEOUT=12\n",
    )
    s = load_settings(path)
    assert s.odoo_url == "http://localhost:8069"  # trailing slash stripped
    assert s.odoo_db == "intelligenz_dev"
    assert s.odoo_api_key == "secret"
    assert s.odoo_timeout == 12.0


def test_environment_overrides_file(tmp_path, monkeypatch):
    path = write_env(tmp_path, "ODOO_URL=http://a\nODOO_DB=intelligenz_dev\nODOO_API_KEY=file\n")
    monkeypatch.setenv("ODOO_API_KEY", "from-env")
    s = load_settings(path)
    assert s.odoo_api_key == "from-env"
    assert s.odoo_timeout == 30.0


def test_missing_values_listed(tmp_path):
    path = write_env(tmp_path, "ODOO_URL=http://a\nODOO_API_KEY=\n")
    with pytest.raises(ConfigError, match="ODOO_DB, ODOO_API_KEY"):
        load_settings(path)


def test_bad_timeout(tmp_path):
    path = write_env(tmp_path, "ODOO_URL=http://a\nODOO_DB=d\nODOO_API_KEY=k\nODOO_TIMEOUT=soon\n")
    with pytest.raises(ConfigError, match="ODOO_TIMEOUT"):
        load_settings(path)


def test_repr_masks_key(tmp_path):
    path = write_env(tmp_path, "ODOO_URL=http://a\nODOO_DB=d\nODOO_API_KEY=supersecret\n")
    s = load_settings(path)
    assert "supersecret" not in repr(s)
    assert "supersecret" not in str(s)
