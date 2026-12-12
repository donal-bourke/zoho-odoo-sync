"""sync_contacts end to end against intelligenz_dev."""

import pytest

from tests.conftest import MAPPINGS
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.odoo.lookup import OdooLookupResolver
from zoho_odoo_sync.sync.partners import sync_contacts

pytestmark = pytest.mark.integration


def test_batch_sync_with_bad_vat_and_bad_record(client, partners, new_zoho_id, load_fixture):
    mapping = load_mapping(MAPPINGS / "res_partner.yaml")
    contacts = []
    for name in ["contact_business.json", "contact_individual.json", "contact_minimal.json", "contact_vendor.json"]:
        c = load_fixture(f"zoho_inventory/{name}")
        c["contact_id"] = new_zoho_id()
        contacts.append(c)
    bad_vat = load_fixture("zoho_inventory/contact_vendor.json")
    bad_vat.update(contact_id=new_zoho_id(), contact_name="Bad VAT GmbH", tax_reg_no="DE123456789")
    broken = load_fixture("zoho_inventory/contact_minimal.json")
    broken.update(contact_id=new_zoho_id(), contact_type="partner")
    contacts += [bad_vat, broken]

    report = sync_contacts(contacts, client=client, mapping=mapping, resolver=OdooLookupResolver(client))
    print(report.summary())

    assert len(report.created) == 5 and report.updated == []
    [vat] = report.of_kind("vat")
    assert vat.zoho_id == bad_vat["contact_id"]
    assert vat.message.startswith("DE123456789: ")
    assert partners.find_by_zoho_id(bad_vat["contact_id"], ["vat"])["vat"] == "DE123456789"
    [failed] = report.failed
    assert failed.zoho_id == broken["contact_id"] and "unexpected value 'partner'" in failed.message
    assert partners.find_by_zoho_id(broken["contact_id"]) is None
    # individual fixture: unknown country (its 60-day terms map to "60 Days")
    assert len(report.of_kind("mapping")) == 1

    again = sync_contacts(contacts, client=client, mapping=mapping, resolver=OdooLookupResolver(client))
    assert again.created == [] and len(again.updated) == 5
    assert [i.kind for i in again.issues].count("vat") == 1


def test_contact_persons_become_children_and_are_archived(client, new_zoho_id, load_fixture):
    """Real Odoo: persons sit under the company, inherit its address, and removal archives them."""
    mapping = load_mapping(MAPPINGS / "res_partner.yaml")
    vendor = load_fixture("zoho_inventory/contact_with_persons.json")
    vendor["contact_id"] = new_zoho_id()
    for p in vendor["contact_persons"]:
        p["contact_person_id"] = new_zoho_id()
    ann_id, bob_id = (p["contact_person_id"] for p in vendor["contact_persons"])
    resolver = OdooLookupResolver(client)

    report = sync_contacts([vendor], client=client, mapping=mapping, resolver=resolver)
    assert report.failed == [] and report.related["contact persons"] == {"created": 2}
    fields = ["name", "parent_id", "type", "is_company", "active", "function", "city", "x_zoho_id"]
    every = {"active_test": False}
    [company] = client.search_read("res.partner", [("x_zoho_id", "=", vendor["contact_id"])], ["id", "child_ids"])
    rows = {r["x_zoho_id"]: r for r in client.search_read(
        "res.partner", [("x_zoho_id", "in", [ann_id, bob_id])], fields, context=every)}
    assert sorted(company["child_ids"]) == sorted(r["id"] for r in rows.values())
    ann = rows[ann_id]
    assert ann["parent_id"][0] == company["id"] and (ann["type"], ann["is_company"]) == ("contact", False)
    assert (ann["name"], ann["function"]) == ("Ann Example", "Purchasing Manager")
    assert ann["city"] == "Dublin"  # Odoo copies the company's address to a "contact" child

    vendor["contact_persons"] = vendor["contact_persons"][:1]  # Bob removed in Zoho
    report = sync_contacts([vendor], client=client, mapping=mapping, resolver=resolver)
    assert report.related["contact persons"] == {"updated": 1, "archived": 1}
    active = {r["x_zoho_id"]: r["active"] for r in client.search_read(
        "res.partner", [("x_zoho_id", "in", [ann_id, bob_id])], ["active", "x_zoho_id"], context=every)}
    assert active == {ann_id: True, bob_id: False}
