"""config/mappings/res_partner_contact_person.yaml: Zoho contact person -> child res.partner."""

import pytest

from tests.conftest import MAPPINGS
from zoho_odoo_sync.mapping import MappingError, load_mapping, parse_mapping


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "res_partner_contact_person.yaml")


@pytest.fixture
def persons(load_fixture):
    return load_fixture("zoho_inventory/contact_with_persons.json")["contact_persons"]


def test_header(mapping):
    assert (mapping.model, mapping.source, mapping.key) == ("res.partner", "zoho_inventory.contact_person", "contact_person_id")
    # Structure (parent, type, company flag) is set by the sync, never by field rules.
    assert not {"parent_id", "type", "is_company", "active"} & set(mapping.target_fields)


def test_full_person(mapping, persons):
    out = mapping.apply(persons[0])
    assert out.zoho_id == "460000000077701" and out.warnings == []
    assert out.vals == {
        "name": "Ann Example",  # salutation "Ms." not mapped: Odoo 19 has no title field
        "email": "ann@components.example.test",
        "phone": "+353 1 555 0200",
        "function": "Purchasing Manager",
    }


def test_first_name_only_and_mobile_fallback(mapping, persons):
    out = mapping.apply(persons[1])
    assert out.vals == {"name": "Bob", "email": False, "phone": "+353 87 555 0202", "function": False}


def test_last_name_only(mapping):
    assert mapping.apply({"contact_person_id": "1", "first_name": " ", "last_name": "Byrne"}).vals["name"] == "Byrne"


def test_no_name_is_an_error(mapping):
    with pytest.raises(MappingError, match="name is required"):
        mapping.apply({"contact_person_id": "1", "first_name": "", "last_name": None, "email": "x@example.test"})


def test_join_skip_empty_and_validation():
    m = parse_mapping({"model": "m", "source": "s", "key": "id",
                       "fields": {"n": {"from": ["a", "b", "c"], "join": "skip_empty"}}})
    assert m.apply({"id": 1, "a": "x", "b": "", "c": 3.0}).vals["n"] == "x 3"
    assert m.apply({"id": 1}).vals["n"] is False
    with pytest.raises(MappingError, match="'join' must be"):
        parse_mapping({"model": "m", "source": "s", "key": "id", "fields": {"n": {"from": ["a", "b"], "join": "x"}}})
