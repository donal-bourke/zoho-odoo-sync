"""Fixtures for tests that hit the real Odoo intelligenz_dev database."""

import uuid
from pathlib import Path

import pytest

from zoho_odoo_sync.odoo import OdooClient, PartnerRepository
from zoho_odoo_sync.settings import load_settings

ALLOWED_DB = "intelligenz_dev"
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
TEST_PREFIX = "pytest-"


@pytest.fixture(scope="session")
def settings():
    s = load_settings(ENV_FILE)
    if s.odoo_db != ALLOWED_DB:
        pytest.fail(
            f"Refusing to run integration tests against database {s.odoo_db!r}; "
            f"only {ALLOWED_DB!r} is allowed.",
            pytrace=False,
        )
    return s


@pytest.fixture(scope="session")
def client(settings):
    with OdooClient(settings) as c:
        fields = c.fields_get("res.partner", ["type"])
        if "x_zoho_id" not in fields:
            pytest.fail(
                "res.partner has no x_zoho_id field in intelligenz_dev. Create it first "
                "(Settings > Technical > Fields: model res.partner, name x_zoho_id, type Char, indexed).",
                pytrace=False,
            )
        yield c


@pytest.fixture(scope="session")
def _created_zoho_ids(client):
    ids: list[str] = []
    yield ids
    if ids:
        leftovers = client.search(
            "res.partner", [("x_zoho_id", "in", ids)], context={"active_test": False}
        )
        if leftovers:
            client.unlink("res.partner", leftovers)


@pytest.fixture
def new_zoho_id(_created_zoho_ids):
    """Factory for unique test Zoho ids; every partner carrying one is deleted at session end."""

    def make() -> str:
        zid = f"{TEST_PREFIX}{uuid.uuid4().hex}"
        _created_zoho_ids.append(zid)
        return zid

    return make


@pytest.fixture
def partners(client):
    return PartnerRepository(client)
