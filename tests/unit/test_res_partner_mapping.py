"""config/mappings/res_partner.yaml: Zoho Inventory contact -> res.partner."""

import pytest

from tests.conftest import MAPPINGS
from zoho_odoo_sync.mapping import MappingError, load_mapping

TABLES = {
    "res.country": {"ireland": 101, "united kingdom": 231, "germany": 57},
    "account.payment.term": {"immediate payment": 1, "15 days": 2, "21 days": 3, "30 days": 4, "45 days": 5},
}


class FakeResolver:
    """Stands in for OdooLookupResolver: exact, case-insensitive name match."""

    def resolve(self, model, field, value):
        assert field == "name"
        return TABLES[model].get(value.lower())


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "res_partner.yaml")


def test_header(mapping):
    assert mapping.model == "res.partner"
    assert mapping.key == "contact_id"


def test_business_contact(mapping, load_fixture):
    out = mapping.apply(load_fixture("zoho_inventory/contact_business.json"), FakeResolver())
    assert out.zoho_id == "460000000012345"
    assert out.warnings == []
    assert out.vals == {
        "name": "Example Widgets Ltd",
        "is_company": True,
        "email": "accounts@widgets.example.test",
        "phone": "+353 1 555 0100",
        "website": "https://widgets.example.test",
        "street": "1 Example Street",
        "street2": "Unit 4",
        "city": "Dublin",
        "zip": "D02 XY00",
        "country_id": 101,
        "vat": "IE1234567T",
        "comment": "Fictional test contact",
        "active": True,
        "customer_rank": 1,
        "supplier_rank": 0,
        "property_payment_term_id": 4,  # Net 30 -> "30 Days"
        "property_supplier_payment_term_id": 4,
    }


def test_individual_inactive_contact(mapping, load_fixture):
    out = mapping.apply(load_fixture("zoho_inventory/contact_individual.json"), FakeResolver())
    assert out.zoho_id == "460000000067890"
    assert out.vals == {
        "name": "Alex Example",
        "is_company": False,
        "email": False,
        "phone": "+44 7700 900123",  # falls back to mobile
        "website": False,
        "street": False,
        "street2": False,
        "city": "Belfast",
        "zip": "BT1 1AA",
        "country_id": False,  # "Atlantis" is unresolvable
        "vat": False,
        "comment": False,
        "active": False,
        "customer_rank": 1,
        "supplier_rank": 0,
        "property_payment_term_id": False,  # 60 days has no Odoo term
        "property_supplier_payment_term_id": False,
    }
    assert len(out.warnings) == 3
    assert "Atlantis" in out.warnings[0]
    assert all("no mapping for 60" in w for w in out.warnings[1:])


def test_vendor_contact(mapping, load_fixture):
    out = mapping.apply(load_fixture("zoho_inventory/contact_vendor.json"), FakeResolver())
    assert out.warnings == []
    assert out.vals["customer_rank"] == 0
    assert out.vals["supplier_rank"] == 1
    assert out.vals["country_id"] == 57
    # payment_terms 0 must not be treated as empty
    assert out.vals["property_payment_term_id"] == 1
    assert out.vals["property_supplier_payment_term_id"] == 1


def test_minimal_contact_defaults(mapping, load_fixture):
    out = mapping.apply(load_fixture("zoho_inventory/contact_minimal.json"), FakeResolver())
    assert out.zoho_id == "460000000099999"  # numeric id coerced to str
    assert out.vals["name"] == "Minimal Example"
    assert out.vals["is_company"] is True
    assert out.vals["active"] is True
    assert out.vals["country_id"] is False
    assert out.vals["customer_rank"] == 1
    assert out.warnings == []
    assert {k for k, v in out.vals.items() if v is False} == {
        "email", "phone", "website", "street", "street2", "city", "zip", "country_id", "vat", "comment",
        "property_payment_term_id", "property_supplier_payment_term_id",
    }


def test_missing_name_rejected(mapping, load_fixture):
    record = load_fixture("zoho_inventory/contact_minimal.json")
    record["contact_name"] = ""
    with pytest.raises(MappingError, match="name is required"):
        mapping.apply(record, FakeResolver())


def test_unknown_sub_type_defaults_to_company(mapping, load_fixture):
    record = load_fixture("zoho_inventory/contact_minimal.json")
    record["customer_sub_type"] = "government"
    assert mapping.apply(record, FakeResolver()).vals["is_company"] is True


def test_unknown_contact_type_rejected(mapping, load_fixture):
    record = load_fixture("zoho_inventory/contact_minimal.json")
    record["contact_type"] = "partner"
    with pytest.raises(MappingError, match="unexpected value 'partner'"):
        mapping.apply(record, FakeResolver())
