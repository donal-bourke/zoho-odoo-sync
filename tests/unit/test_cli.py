"""CLI guards and the dry-run printer (no network)."""

import io

from zoho_odoo_sync import cli
from tests.fakes import FakeResolver

ENV = """ODOO_URL=http://localhost:8069
ODOO_DB=intelligenz_dev
ODOO_API_KEY=k
ZOHO_CLIENT_ID=cid
ZOHO_CLIENT_SECRET=cs
ZOHO_REFRESH_TOKEN=rt
ZOHO_ACCOUNTS_URL=https://accounts.zoho.eu
ZOHO_API_DOMAIN=https://www.zohoapis.eu
ZOHO_ORG_ID=1
"""


def env_file(tmp_path, monkeypatch, text=ENV):
    for line in ENV.splitlines():
        monkeypatch.delenv(line.split("=")[0], raising=False)
    path = tmp_path / ".env"
    path.write_text(text)
    return path


def test_refuses_mismatched_db(tmp_path, monkeypatch, capsys):
    path = env_file(tmp_path, monkeypatch)
    assert cli.main(["sync", "contacts", "--db", "production"], env_file=path) == 2
    assert "does not match ODOO_DB" in capsys.readouterr().err


def test_missing_zoho_settings(tmp_path, monkeypatch, capsys):
    path = env_file(tmp_path, monkeypatch, ENV.replace("ZOHO_ORG_ID=1", "ZOHO_ORG_ID="))
    assert cli.main(["sync", "contacts", "--db", "intelligenz_dev"], env_file=path) == 2
    assert "ZOHO_ORG_ID" in capsys.readouterr().err


def test_dry_run_prints_values_and_counts_failures(load_fixture):
    from zoho_odoo_sync.mapping import load_mapping

    mapping = load_mapping(cli.MAPPINGS / "res_partner.yaml")
    records = [load_fixture("zoho_inventory/contact_vendor.json"), {"contact_id": "x"}]  # 2nd lacks a name
    out = io.StringIO()
    assert cli.dry_run(records, mapping, FakeResolver(), out=out) == 1
    text = out.getvalue()
    assert "-> res.partner:" in text and "FAIL" in text
    assert "2 read, 1 mapped, 1 failed (dry run, nothing written)" in text
