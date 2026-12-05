"""res_partner.yaml against the real intelligenz_dev schema and data."""

import pytest

from tests.conftest import MAPPINGS
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.odoo.lookup import OdooLookupResolver

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "res_partner.yaml")


@pytest.fixture
def resolver(client):
    return OdooLookupResolver(client)


def test_target_fields_exist_and_are_writable(mapping, client):
    fields = client.fields_get(mapping.model, ["type", "readonly", "relation"])
    missing = [f for f in mapping.target_fields if f not in fields]
    assert not missing, f"res_partner.yaml targets fields Odoo does not have: {missing}"
    readonly = [f for f in mapping.target_fields if fields[f]["readonly"]]
    assert not readonly, f"res_partner.yaml targets read-only fields: {readonly}"
    for rule in mapping.rules:
        if rule.lookup:
            assert fields[rule.target]["type"] == "many2one"
            assert fields[rule.target]["relation"] == rule.lookup[0]


def test_country_lookup_is_case_insensitive_and_exact(resolver):
    ie = resolver.resolve("res.country", "name", "Ireland")
    assert ie is not None
    assert resolver.resolve("res.country", "name", "ireland") == ie
    assert resolver.resolve("res.country", "name", "Irel%") is None  # wildcards escaped
    assert resolver.resolve("res.country", "name", "Atlantis") is None


@pytest.mark.parametrize("fixture", ["contact_business.json", "contact_individual.json", "contact_minimal.json"])
def test_fixture_round_trip(fixture, mapping, resolver, partners, new_zoho_id, load_fixture):
    record = load_fixture(f"zoho_inventory/{fixture}")
    record["contact_id"] = new_zoho_id()  # unique, cleaned up after the session
    out = mapping.apply(record, resolver)

    pid, created = partners.upsert(out.zoho_id, out.vals)
    assert created is True
    # Second sync of the same Zoho record must be a no-op update on the same partner.
    assert partners.upsert(out.zoho_id, mapping.apply(record, resolver).vals) == (pid, False)

    rec = partners.find_by_zoho_id(out.zoho_id, ["name", "is_company", "phone", "city", "country_id", "vat", "active"])
    assert rec["id"] == pid
    assert rec["name"] == out.vals["name"]
    assert rec["is_company"] is out.vals["is_company"]
    assert rec["phone"] == out.vals["phone"]
    assert rec["city"] == out.vals["city"]
    assert rec["vat"] == out.vals["vat"]
    assert rec["active"] is out.vals["active"]
    # many2one comes back as [id, display_name] or False
    assert (rec["country_id"] or [False])[0] == out.vals["country_id"]


def test_zoho_change_propagates(mapping, resolver, partners, new_zoho_id, load_fixture):
    record = load_fixture("zoho_inventory/contact_business.json")
    record["contact_id"] = new_zoho_id()
    pid, _ = partners.upsert(*_unpack(mapping.apply(record, resolver)))

    record["email"] = ""  # cleared in Zoho
    record["billing_address"]["city"] = "Galway"
    record["status"] = "inactive"
    assert partners.upsert(*_unpack(mapping.apply(record, resolver))) == (pid, False)

    rec = partners.find_by_zoho_id(record["contact_id"], ["email", "city", "active"])
    assert rec["email"] is False
    assert rec["city"] == "Galway"
    assert rec["active"] is False


def _unpack(out):
    return out.zoho_id, out.vals
