"""Read-only checks against the live Zoho Inventory dev org.

Every real contact and item must map without errors: this is where field-name
guesses in the YAML get caught. Skipped when the Zoho settings are absent.
"""

import pytest

from zoho_odoo_sync.cli import MAPPINGS
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.odoo.errors import ConfigError
from zoho_odoo_sync.odoo.lookup import OdooLookupResolver
from zoho_odoo_sync.settings import load_zoho_settings
from zoho_odoo_sync.zoho.client import ZohoInventoryClient

from tests.conftest import ROOT

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def zoho():
    try:
        settings = load_zoho_settings(ROOT / ".env")
    except ConfigError as exc:
        pytest.skip(str(exc))
    with ZohoInventoryClient(settings) as client:
        yield client


@pytest.fixture(scope="module")
def contacts(zoho):
    return list(zoho.iter_contacts())


@pytest.fixture(scope="module")
def items(zoho):
    return list(zoho.iter_items())


def test_contacts_are_detail_records(contacts):
    for c in contacts:
        assert c["contact_id"] and "billing_address" in c and "tax_reg_no" in c


@pytest.mark.parametrize("entity, mapping_file", [("contacts", "res_partner.yaml"), ("items", "product_template.yaml")])
def test_every_live_record_maps(request, client, entity, mapping_file):
    records = request.getfixturevalue(entity)
    if not records:
        pytest.skip(f"no {entity} in the Zoho dev org yet")
    mapping = load_mapping(MAPPINGS / mapping_file)
    resolver = OdooLookupResolver(client)
    for record in records:
        mapped = mapping.apply(record, resolver)
        assert not mapped.warnings, mapped.warnings
        missing = set(mapping.target_fields) - set(mapped.vals)
        assert not missing


def test_every_live_contact_person_maps(contacts):
    persons = [p for c in contacts for p in c.get("contact_persons") or []]
    if not persons:
        pytest.skip("no contact persons in the Zoho dev org yet")
    mapping = load_mapping(MAPPINGS / "res_partner_contact_person.yaml")
    for person in persons:
        mapped = mapping.apply(person)
        assert not mapped.warnings, mapped.warnings
        assert set(mapping.target_fields) <= set(mapped.vals)
