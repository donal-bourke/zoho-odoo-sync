"""res_partner.yaml against the real intelligenz_dev schema and data."""

import pytest

from tests.conftest import MAPPINGS
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.odoo import OdooAPIError, PartnerRepository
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


def test_mapped_lookup_values_exist(mapping, resolver):
    """Every value a map feeds into a lookup (e.g. payment term names) must exist in Odoo."""
    missing = [
        (rule.target, name)
        for rule in mapping.rules
        if rule.lookup and rule.value_map
        for name in rule.value_map.values()
        if resolver.resolve(*rule.lookup, name, [list(d) for d in rule.lookup_domain] or None) is None
    ]
    assert not missing, f"lookup targets not found in intelligenz_dev: {missing}"


@pytest.mark.parametrize(
    "fixture",
    ["contact_business.json", "contact_individual.json", "contact_minimal.json", "contact_vendor.json"],
)
def test_fixture_round_trip(fixture, mapping, resolver, partners, new_zoho_id, load_fixture):
    record = load_fixture(f"zoho_inventory/{fixture}")
    record["contact_id"] = new_zoho_id()  # unique, cleaned up after the session
    out = mapping.apply(record, resolver)

    pid, created = partners.upsert(out.zoho_id, out.vals)
    assert created is True
    # Second sync of the same Zoho record must be a no-op update on the same partner.
    assert partners.upsert(out.zoho_id, mapping.apply(record, resolver).vals) == (pid, False)

    m2o = ["country_id", "property_payment_term_id", "property_supplier_payment_term_id"]
    rec = partners.find_by_zoho_id(
        out.zoho_id,
        ["name", "is_company", "phone", "city", "vat", "active", "customer_rank", "supplier_rank", *m2o],
    )
    assert rec["id"] == pid
    assert rec["name"] == out.vals["name"]
    assert rec["is_company"] is out.vals["is_company"]
    assert rec["phone"] == out.vals["phone"]
    assert rec["city"] == out.vals["city"]
    assert rec["vat"] == out.vals["vat"]
    assert rec["active"] is out.vals["active"]
    assert rec["customer_rank"] == (out.vals["customer_rank"] or 0)
    assert rec["supplier_rank"] == (out.vals["supplier_rank"] or 0)
    # many2one comes back as [id, display_name] or False
    for f in m2o:
        assert (rec[f] or [False])[0] == out.vals[f], f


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


def test_invalid_vat_is_synced_as_is(mapping, resolver, partners, new_zoho_id, load_fixture):
    """The sync skips base_vat validation: a malformed Zoho VAT is copied, not rejected."""
    record = load_fixture("zoho_inventory/contact_vendor.json")
    record["contact_id"] = new_zoho_id()
    record["tax_reg_no"] = "DE123456789"  # bad check digit, country Germany
    pid, created = partners.upsert(*_unpack(mapping.apply(record, resolver)))
    assert created is True
    record["tax_reg_no"] = "DE000000001"  # still invalid, on update
    assert partners.upsert(*_unpack(mapping.apply(record, resolver))) == (pid, False)
    assert partners.find_by_zoho_id(record["contact_id"], ["vat"])["vat"] == "DE000000001"


def test_vat_check_still_applies_when_opted_in(mapping, resolver, client, new_zoho_id, load_fixture):
    strict = PartnerRepository(client, validate_vat=True)
    record = load_fixture("zoho_inventory/contact_vendor.json")
    record["contact_id"] = new_zoho_id()
    record["tax_reg_no"] = "DE123456789"
    with pytest.raises(OdooAPIError) as ei:
        strict.upsert(*_unpack(mapping.apply(record, resolver)))
    assert ei.value.status_code == 422
    assert ei.value.name == "odoo.exceptions.ValidationError"
    assert strict.find_by_zoho_id(record["contact_id"]) is None
