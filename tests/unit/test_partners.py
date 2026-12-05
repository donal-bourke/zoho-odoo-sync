"""PartnerRepository logic against an in-memory fake of OdooClient."""

import itertools

import pytest

from zoho_odoo_sync.odoo.errors import DuplicateZohoId, RecordNotFound
from zoho_odoo_sync.odoo.partners import PartnerRepository


class FakeClient:
    """Implements just enough of OdooClient for '=' domains on res.partner."""

    def __init__(self):
        self.records: dict[int, dict] = {}
        self._ids = itertools.count(1)
        self.calls: list[tuple] = []

    def _match(self, domain):
        out = []
        for rid, rec in self.records.items():
            if all(op == "=" and rec.get(f) == v for f, op, v in domain):
                out.append(rid)
        return out

    def search(self, model, domain, *, limit=None, context=None):
        self.calls.append(("search", domain, context))
        return self._match(domain)[:limit]

    def search_read(self, model, domain, fields=None, *, limit=None, order=None, context=None):
        self.calls.append(("search_read", domain, context))
        ids = self._match(domain)[:limit]
        return [{"id": i, **{f: self.records[i].get(f) for f in fields or [] if f != "id"}} for i in ids]

    def create(self, model, vals_list, *, context=None):
        self.calls.append(("create", vals_list, context))
        new = []
        for vals in vals_list:
            rid = next(self._ids)
            self.records[rid] = {"active": True, **vals}
            new.append(rid)
        return new

    def write(self, model, ids, vals, *, context=None):
        self.calls.append(("write", ids, vals, context))
        for i in ids:
            self.records[i].update(vals)
        return True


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
