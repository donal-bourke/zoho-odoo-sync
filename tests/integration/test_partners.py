"""res.partner CRUD keyed on x_zoho_id, against intelligenz_dev via JSON-2."""

import dataclasses

import pytest

from zoho_odoo_sync.odoo import DuplicateZohoId, OdooAPIError, OdooClient, RecordNotFound

pytestmark = pytest.mark.integration


def test_create_then_find(partners, new_zoho_id):
    zid = new_zoho_id()
    pid = partners.create(zid, {"name": "Pytest Create", "email": "create@example.test"})
    rec = partners.find_by_zoho_id(zid)
    assert rec["id"] == pid
    assert rec["name"] == "Pytest Create"
    assert rec["email"] == "create@example.test"
    assert rec["x_zoho_id"] == zid


def test_find_missing_returns_none(partners, new_zoho_id):
    assert partners.find_by_zoho_id(new_zoho_id()) is None


def test_create_twice_refused(partners, new_zoho_id):
    zid = new_zoho_id()
    partners.create(zid, {"name": "Pytest Once"})
    with pytest.raises(DuplicateZohoId):
        partners.create(zid, {"name": "Pytest Twice"})


def test_update(partners, new_zoho_id):
    zid = new_zoho_id()
    pid = partners.create(zid, {"name": "Pytest Before", "phone": "111"})
    assert partners.update(zid, {"name": "Pytest After"}) == pid
    rec = partners.find_by_zoho_id(zid)
    assert rec["name"] == "Pytest After"
    assert rec["phone"] == "111"


def test_update_missing_raises(partners, new_zoho_id):
    with pytest.raises(RecordNotFound):
        partners.update(new_zoho_id(), {"name": "nobody"})


def test_upsert_is_idempotent(partners, client, new_zoho_id):
    zid = new_zoho_id()
    vals = {"name": "Pytest Upsert", "email": "upsert@example.test"}
    first = partners.upsert(zid, vals)
    second = partners.upsert(zid, vals)
    third = partners.upsert(zid, {**vals, "name": "Pytest Upsert v2"})
    assert first[1] is True
    assert second == (first[0], False)
    assert third == (first[0], False)
    ids = client.search("res.partner", [("x_zoho_id", "=", zid)], context={"active_test": False})
    assert ids == [first[0]]
    assert partners.find_by_zoho_id(zid)["name"] == "Pytest Upsert v2"


def test_upsert_reuses_archived_partner(partners, client, new_zoho_id):
    zid = new_zoho_id()
    pid = partners.create(zid, {"name": "Pytest Archived"})
    client.write("res.partner", [pid], {"active": False})
    assert partners.upsert(zid, {"name": "Pytest Revived"}) == (pid, False)
    rec = partners.find_by_zoho_id(zid)
    assert rec["active"] is False  # upsert does not silently un-archive
    assert rec["name"] == "Pytest Revived"


def test_domain_search(partners, new_zoho_id):
    a, b = new_zoho_id(), new_zoho_id()
    partners.create(a, {"name": "Pytest Search A"})
    partners.create(b, {"name": "Pytest Search B"})
    rows = partners.search([("x_zoho_id", "in", [a, b])], ["name", "x_zoho_id"])
    assert sorted(r["x_zoho_id"] for r in rows) == sorted([a, b])


def test_duplicate_zoho_id_detected(partners, client, new_zoho_id):
    zid = new_zoho_id()
    # Bypass the repository to simulate pre-existing bad data.
    client.create("res.partner", [{"name": "Pytest Dup 1", "x_zoho_id": zid}, {"name": "Pytest Dup 2", "x_zoho_id": zid}])
    with pytest.raises(DuplicateZohoId) as ei:
        partners.find_by_zoho_id(zid)
    assert len(ei.value.ids) == 2


def test_bad_api_key_rejected(settings):
    bad = dataclasses.replace(settings, odoo_api_key="0" * 40)
    with OdooClient(bad) as c, pytest.raises(OdooAPIError) as ei:
        c.search("res.partner", [], limit=1)
    assert ei.value.status_code == 401
