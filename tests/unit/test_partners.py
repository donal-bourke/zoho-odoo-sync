"""PartnerRepository logic against an in-memory fake of OdooClient."""

import pytest

from zoho_odoo_sync.odoo.errors import DuplicateZohoId, RecordNotFound
from tests.fakes import FakeClient
from zoho_odoo_sync.odoo.partners import PartnerRepository


@pytest.fixture
def fake():
    return FakeClient()


@pytest.fixture
def repo(fake):
    return PartnerRepository(fake)


def test_upsert_creates_then_updates(repo, fake):
    pid, created = repo.upsert("Z1", {"name": "Acme"})
    assert created is True
    pid2, created2 = repo.upsert("Z1", {"name": "Acme Ltd"})
    assert (pid2, created2) == (pid, False)
    assert len(fake.records) == 1
    assert fake.records[pid] == {"active": True, "name": "Acme Ltd", "x_zoho_id": "Z1"}


def test_lookups_include_archived(repo, fake):
    repo.find_by_zoho_id("Z1")
    assert fake.calls[-1][2] == {"active_test": False}


def test_upsert_reuses_archived(repo, fake):
    [rid] = fake.create("res.partner", [{"name": "Old", "x_zoho_id": "Z1", "active": False}])
    pid, created = repo.upsert("Z1", {"name": "New"})
    assert (pid, created) == (rid, False)


def test_create_refuses_existing(repo):
    repo.create("Z1", {"name": "A"})
    with pytest.raises(DuplicateZohoId):
        repo.create("Z1", {"name": "B"})


def test_update_missing_raises(repo):
    with pytest.raises(RecordNotFound):
        repo.update("nope", {"name": "x"})


def test_duplicate_detection(repo, fake):
    fake.create("res.partner", [{"x_zoho_id": "Z1"}, {"x_zoho_id": "Z1"}])
    with pytest.raises(DuplicateZohoId) as ei:
        repo.find_by_zoho_id("Z1")
    assert ei.value.ids == [1, 2]


@pytest.mark.parametrize("bad", ["", "   ", None, 123])
def test_rejects_bad_zoho_id(repo, bad):
    with pytest.raises(ValueError):
        repo.upsert(bad, {"name": "x"})


def test_rejects_conflicting_zoho_id_in_vals(repo):
    with pytest.raises(ValueError, match="conflicts"):
        repo.upsert("Z1", {"name": "x", "x_zoho_id": "Z2"})


def test_matching_zoho_id_in_vals_is_allowed(repo, fake):
    pid, _ = repo.upsert("Z1", {"name": "x", "x_zoho_id": "Z1"})
    assert fake.records[pid]["x_zoho_id"] == "Z1"


def test_zoho_id_is_stripped(repo, fake):
    pid, _ = repo.upsert("  Z1 ", {"name": "x"})
    assert fake.records[pid]["x_zoho_id"] == "Z1"


def test_writes_skip_vat_check_by_default(repo, fake):
    repo.upsert("Z1", {"name": "A", "vat": "bad"})
    repo.upsert("Z1", {"vat": "still bad"})
    writes = [c for c in fake.calls if c[0] in ("create", "write")]
    assert [c[0] for c in writes] == ["create", "write"]
    assert all(c[-1] == {"no_vat_validation": True} for c in writes)


def test_validate_vat_opt_in(fake):
    repo = PartnerRepository(fake, validate_vat=True)
    repo.upsert("Z1", {"name": "A"})
    repo.upsert("Z1", {"name": "B"})
    assert all(c[-1] is None for c in fake.calls if c[0] in ("create", "write"))
