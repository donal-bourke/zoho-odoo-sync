"""Fixtures for tests that hit the real Odoo intelligenz_dev database."""

import uuid
from pathlib import Path

import pytest

from zoho_odoo_sync.odoo import OdooClient, PartnerRepository, ProductRepository
from zoho_odoo_sync.settings import load_settings

ALLOWED_DB = "intelligenz_dev"
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
TEST_PREFIX = "pytest-"
# Models that carry x_zoho_id; test records in any of them are cleaned up.
SYNCED_MODELS = ("res.partner", "product.template")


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
        for model in SYNCED_MODELS:
            if "x_zoho_id" not in c.fields_get(model, ["type"]):
                pytest.fail(
                    f"{model} has no x_zoho_id field in intelligenz_dev. Create it first "
                    f"(Settings > Technical > Fields: model {model}, name x_zoho_id, type Char, indexed).",
                    pytrace=False,
                )
        yield c


def _delete_test_records(client, domain):
    for model in SYNCED_MODELS:
        leftovers = client.search(model, domain, context={"active_test": False})
        if leftovers:
            client.unlink(model, leftovers)


@pytest.fixture(scope="session")
def _created_zoho_ids(client):
    # A killed run never reaches its teardown: clear its leftovers first, or they break this run
    # (e.g. a leftover product holding the unique test barcode).
    _delete_test_records(client, [("x_zoho_id", "=like", f"{TEST_PREFIX}%")])
    ids: list[str] = []
    yield ids
    if ids:
        _delete_test_records(client, [("x_zoho_id", "in", ids)])


@pytest.fixture
def new_zoho_id(_created_zoho_ids):
    """Factory for unique test Zoho ids; every synced record carrying one is deleted at session end."""

    def make() -> str:
        zid = f"{TEST_PREFIX}{uuid.uuid4().hex}"
        _created_zoho_ids.append(zid)
        return zid

    return make


@pytest.fixture
def partners(client):
    return PartnerRepository(client)


@pytest.fixture
def products(client):
    return ProductRepository(client)
