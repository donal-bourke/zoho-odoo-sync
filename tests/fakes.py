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


TABLES = {
    "res.country": {"ireland": 101, "united kingdom": 231, "germany": 57},
    "account.payment.term": {"immediate payment": 1, "15 days": 2, "21 days": 3, "30 days": 4, "45 days": 5, "60 days": 11},
    "uom.uom": {"units": 1, "hours": 3, "days": 4, "kg": 12, "g": 13, "l": 10, "ml": 11, "m": 5, "mm": 6},
    "product.category": {"goods": 1, "expenses": 2, "services": 3},
}

# Same names exist for sale and purchase, as in l10n_ie: keyed by (type_tax_use, name).
TAXES = {
    ("sale", "23% g"): 1, ("sale", "23% s"): 2, ("sale", "13.5% g"): 3, ("sale", "13.5% s"): 4,
    ("sale", "9% g"): 5, ("sale", "9% s"): 6, ("sale", "0% g"): 8, ("sale", "0% s"): 9,
    ("purchase", "23% g"): 16, ("purchase", "23% s"): 17, ("purchase", "13.5% g"): 22, ("purchase", "13.5% s"): 23,
    ("purchase", "9% g"): 28, ("purchase", "9% s"): 29, ("purchase", "0% g"): 35, ("purchase", "0% s"): 36,
}


class FakeResolver:
    """Stands in for OdooLookupResolver: exact, case-insensitive name match."""

    def resolve(self, model, field, value, domain=None):
        assert field == "name"
        if model == "account.tax":
            [(f, op, use)] = domain  # tax lookups must say sale or purchase
            assert (f, op) == ("type_tax_use", "=")
            return TAXES.get((use, value.lower()))
        assert not domain
        return TABLES[model].get(value.lower())
