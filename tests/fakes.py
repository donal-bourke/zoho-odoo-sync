"""In-memory stand-ins for Odoo, shared by unit tests."""

import itertools

from zoho_odoo_sync.odoo.errors import OdooAPIError


class FakeClient:
    """Implements just enough of OdooClient for '=' domains on res.partner."""

    def __init__(self, *, bad_vats=(), always_invalid_names=()):
        self.bad_vats = set(bad_vats)  # rejected unless context has no_vat_validation
        self.always_invalid_names = set(always_invalid_names)  # rejected regardless (non-VAT rule)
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

    def _validate(self, vals, context):
        if vals.get("name") in self.always_invalid_names:
            raise OdooAPIError(422, f"Invalid name {vals['name']}", name="odoo.exceptions.ValidationError")
        if vals.get("vat") in self.bad_vats and not (context or {}).get("no_vat_validation"):
            raise OdooAPIError(
                422, f"The VAT number [{vals['vat']}] does not seem to be valid.", name="odoo.exceptions.ValidationError"
            )

    def create(self, model, vals_list, *, context=None):
        self.calls.append(("create", vals_list, context))
        for vals in vals_list:
            self._validate(vals, context)
        new = []
        for vals in vals_list:
            rid = next(self._ids)
            self.records[rid] = {"active": True, **vals}
            new.append(rid)
        return new

    def write(self, model, ids, vals, *, context=None):
        self.calls.append(("write", ids, vals, context))
        self._validate(vals, context)
        for i in ids:
            self.records[i].update(vals)
        return True
