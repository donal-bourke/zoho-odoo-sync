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
    bad_vat.update(contact_id=new_zoho_id(), contact_name="Bad VAT GmbH", vat_reg_no="DE123456789")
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
    # individual fixture: unknown country + unmapped 60-day terms (x2)
    assert len(report.of_kind("mapping")) == 3

    again = sync_contacts(contacts, client=client, mapping=mapping, resolver=OdooLookupResolver(client))
    assert again.created == [] and len(again.updated) == 5
    assert [i.kind for i in again.issues].count("vat") == 1
