"""sync_contacts with contact persons: children under the company, archiving, edge cases."""

import copy

import pytest

from tests.conftest import MAPPINGS
from tests.fakes import FakeClient, FakeResolver
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.sync.partners import sync_contacts


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "res_partner.yaml")


@pytest.fixture
def vendor(load_fixture):
    return load_fixture("zoho_inventory/contact_with_persons.json")


def run(client, mapping, *contacts):
    return sync_contacts(list(contacts), client=client, mapping=mapping, resolver=FakeResolver())


def by_zoho_id(client):
    return {r["x_zoho_id"]: {"id": rid, **r} for rid, r in client.records.items()}


def test_persons_created_under_company(mapping, vendor):
    client = FakeClient()
    report = run(client, mapping, vendor)
    assert report.created == [vendor["contact_id"]] and report.failed == []
    recs = by_zoho_id(client)
    company = recs[vendor["contact_id"]]
    ann, bob = recs["460000000077701"], recs["460000000077702"]
    for person in (ann, bob):
        assert person["parent_id"] == company["id"]
        assert (person["type"], person["is_company"], person["active"]) == ("contact", False, True)
    assert (ann["name"], ann["function"], bob["name"]) == ("Ann Example", "Purchasing Manager", "Bob")
    assert report.related["contact persons"] == {"created": 2}
    assert "contact persons: 2 created, 0 updated, 0 archived" in report.summary()


def test_resync_updates_without_duplicates(mapping, vendor):
    client = FakeClient()
    run(client, mapping, vendor)
    vendor["contact_persons"][0]["designation"] = "Head of Purchasing"
    report = run(client, mapping, vendor)
    assert len(client.records) == 3
    assert by_zoho_id(client)["460000000077701"]["function"] == "Head of Purchasing"
    assert report.related["contact persons"] == {"updated": 2}


def test_removed_person_is_archived_and_comes_back(mapping, vendor):
    client = FakeClient()
    run(client, mapping, vendor)
    full = copy.deepcopy(vendor)
    vendor["contact_persons"] = vendor["contact_persons"][:1]  # Bob removed in Zoho
    report = run(client, mapping, vendor)
    assert by_zoho_id(client)["460000000077702"]["active"] is False
    assert by_zoho_id(client)["460000000077701"]["active"] is True
    assert report.related["contact persons"]["archived"] == 1

    run(client, mapping, full)  # Bob re-added in Zoho: same record, active again
    assert by_zoho_id(client)["460000000077702"]["active"] is True
    assert len(client.records) == 3


def test_all_persons_removed_archives_all(mapping, vendor):
    client = FakeClient()
    run(client, mapping, vendor)
    vendor["contact_persons"] = []
    run(client, mapping, vendor)
    assert [r["active"] for z, r in by_zoho_id(client).items() if z != vendor["contact_id"]] == [False, False]


def test_hand_made_children_are_never_archived(mapping, vendor):
    client = FakeClient()
    run(client, mapping, vendor)
    company_id = by_zoho_id(client)[vendor["contact_id"]]["id"]
    [manual] = client.create("res.partner", [{"name": "Added in Odoo", "parent_id": company_id}])
    vendor["contact_persons"] = []
    run(client, mapping, vendor)
    assert client.records[manual]["active"] is True


def test_summary_record_without_person_list_archives_nothing(mapping, vendor):
    client = FakeClient()
    run(client, mapping, vendor)
    del vendor["contact_persons"]  # e.g. a list-endpoint summary, not a detail record
    run(client, mapping, vendor)
    assert all(r["active"] for r in client.records.values())


def test_individual_contacts_get_no_child_persons(mapping, vendor):
    client = FakeClient()
    vendor["customer_sub_type"] = "individual"
    run(client, mapping, vendor)
    assert len(client.records) == 1


def test_bad_person_is_reported_and_kept_but_company_syncs(mapping, vendor):
    client = FakeClient()
    run(client, mapping, vendor)
    vendor["contact_persons"][1]["first_name"] = ""  # Bob now has no name at all
    report = run(client, mapping, vendor)
    assert report.updated == [vendor["contact_id"]] and report.failed == []
    [issue] = report.of_kind("person")
    assert "name is required" in issue.message
    assert by_zoho_id(client)["460000000077702"]["active"] is True  # still in Zoho: not archived
    assert "Contact person problems" in report.summary()
