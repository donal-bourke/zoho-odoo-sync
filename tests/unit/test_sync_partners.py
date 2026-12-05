"""sync_contacts: report building and the VAT fallback, against a fake Odoo."""

import pytest

from tests.conftest import MAPPINGS
from tests.fakes import FakeClient
from tests.unit.test_res_partner_mapping import FakeResolver
from zoho_odoo_sync.mapping import load_mapping
from zoho_odoo_sync.sync.partners import sync_contacts


@pytest.fixture(scope="module")
def mapping():
    return load_mapping(MAPPINGS / "res_partner.yaml")


def contact(zid, name, **extra):
    return {"contact_id": zid, "contact_name": name, "contact_type": "customer", **extra}


def run(client, mapping, contacts):
    return sync_contacts(contacts, client=client, mapping=mapping, resolver=FakeResolver())


def test_created_then_updated(mapping):
    client = FakeClient()
    contacts = [contact("1", "A"), contact("2", "B")]
    first = run(client, mapping, contacts)
    assert (first.created, first.updated, first.issues) == (["1", "2"], [], [])
    second = run(client, mapping, contacts)
    assert (second.created, second.updated, second.issues) == ([], ["1", "2"], [])
    assert len(client.records) == 2


def test_valid_vat_is_written_once_with_check_on(mapping):
    client = FakeClient()
    report = run(client, mapping, [contact("1", "A", vat_reg_no="IE1234567T")])
    writes = [c for c in client.calls if c[0] in ("create", "write")]
    assert len(writes) == 1 and writes[0][-1] is None  # validated, no fallback
    assert report.of_kind("vat") == []


def test_bad_vat_synced_and_listed(mapping):
    client = FakeClient(bad_vats={"DE123456789"})
    report = run(client, mapping, [contact("1", "Bad VAT GmbH", vat_reg_no="DE123456789"), contact("2", "Fine")])
    assert report.created == ["1", "2"]
    [issue] = report.of_kind("vat")
    assert (issue.zoho_id, issue.name) == ("1", "Bad VAT GmbH")
    assert issue.message.startswith("DE123456789: The VAT number")
    stored = next(r for r in client.records.values() if r["x_zoho_id"] == "1")
    assert stored["vat"] == "DE123456789"
    # Update path takes the same fallback.
    again = run(client, mapping, [contact("1", "Bad VAT GmbH", vat_reg_no="DE123456789")])
    assert again.updated == ["1"] and len(again.of_kind("vat")) == 1


def test_non_vat_validation_error_is_a_failure(mapping):
    client = FakeClient(always_invalid_names={"Broken"})
    report = run(client, mapping, [contact("1", "Broken", vat_reg_no="IE1234567T"), contact("2", "Fine")])
    assert report.created == ["2"]
    [failure] = report.failed
    assert failure.zoho_id == "1" and "Invalid name" in failure.message
    assert report.of_kind("vat") == []


def test_bad_records_do_not_stop_the_run(mapping):
    client = FakeClient()
    report = run(client, mapping, [
        contact("1", ""),                                 # required name missing
        contact("2", "Odd", contact_type="partner"),      # unknown enum value
        {"contact_name": "No id"},                        # no key
        contact("3", "Good"),
    ])
    assert report.created == ["3"]
    assert [f.zoho_id for f in report.failed] == ["1", "2", "?"]


def test_mapping_warnings_reported(mapping):
    report = run(FakeClient(), mapping, [
        contact("1", "Far Away", billing_address={"country": "Atlantis"}, payment_terms=60),
    ])
    assert report.created == ["1"]
    assert len(report.of_kind("mapping")) == 3


def test_summary_lists_each_kind(mapping):
    client = FakeClient(bad_vats={"BADVAT"})
    report = run(client, mapping, [
        contact("1", "Bad VAT Ltd", vat_reg_no="BADVAT"),
        contact("2", ""),
        contact("3", "Far", billing_address={"country": "Atlantis"}),
    ])
    text = report.summary()
    assert text.splitlines()[0] == "res.partner: 2 created, 0 updated, 1 failed, 2 warnings"
    assert "VAT number rejected" in text and "1 Bad VAT Ltd: BADVAT:" in text
    assert "Failed (not synced)" in text and "Mapping warnings" in text


def test_messages_do_not_repeat_record_prefix(mapping):
    report = run(FakeClient(), mapping, [
        contact("1", "Far", billing_address={"country": "Atlantis"}),
        contact("2", "Odd", contact_type="partner"),
    ])
    assert report.of_kind("mapping")[0].message.startswith("country_id: no res.country")
    assert report.failed[0].message.startswith("customer_rank: unexpected value 'partner'")
