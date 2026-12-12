"""YAML-driven Zoho -> Odoo field mapping.

A mapping file looks like::

    model: res.partner            # Odoo model
    source: zoho_inventory.contact
    key: contact_id               # Zoho field that becomes x_zoho_id
    fields:
      name:     {from: contact_name, required: true}
      phone:    {from: [phone, mobile]}          # first non-empty wins
      street:   {from: billing_address.address}  # dotted path into nested dicts
      is_company:
        from: customer_sub_type
        map: {business: true, individual: false}
        default: true                            # when empty
        unmapped: default                        # and for unknown values
      uom_id:
        from: unit
        map: {pcs: Units, kg: kg}
        default: Units                           # defaults are looked up too
        lookup: {model: uom.uom, field: name}
      country_id:
        from: billing_address.country
        lookup: {model: res.country, field: name}
      name:
        from: [first_name, last_name]            # "Ann Smith", or "Ann" if no surname
        join: skip_empty
      taxes_id:
        from: [tax_percentage, product_type]     # with join: "23 goods"
        join: true
        map: {23 goods: 23% G, 23 service: 23% S}
        lookup: {model: account.tax, field: name, domain: [[type_tax_use, =, sale]]}
        x2many: set                              # write as [(6, 0, [id])]
        when: tax_id                             # only if Zoho has a tax set at all
      location_id:
        value: WH/Stock                          # a constant instead of 'from'
        lookup: {model: stock.location, field: complete_name}

Rule semantics, applied in order (``value`` instead of ``from`` skips steps 0-3:
the constant is used as is, then looked up if ``lookup`` is given):
0. ``when``: a dotted path; if it is empty the source value counts as empty
   (Zoho sends ``tax_percentage: 0`` for "no tax", so the tax id decides).
1. ``from``: one dotted path or a list of them; the first non-empty value is used.
   Strings are stripped; ``None`` and ``""`` count as empty. With ``join: true``
   all paths are read and joined with a space (numbers formatted without a
   trailing ``.0``); if any part is empty the whole value is empty. With
   ``join: skip_empty`` empty parts are left out instead (empty only if all are).
2. Empty value: ``required`` raises MappingError; otherwise ``default`` if given,
   else ``False`` (which clears the field in Odoo, so Zoho deletions propagate).
3. ``map``: translate the value. A value missing from the map is handled by
   ``unmapped``: ``error`` (the default: unknown enum values are loud) raises
   MappingError; ``warn`` gives ``False`` plus a warning; ``default`` uses ``default``.
4. ``lookup``: resolve the value (including a ``default``) to a record id via the
   resolver, optionally restricted by ``domain``; an unresolved value becomes
   ``False`` and adds a warning instead of failing the record.
5. ``x2many: set``: write the result as a many2many replace command,
   ``[(6, 0, [id])]``, or ``[(6, 0, [])]`` when empty (clearing the field).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import yaml

_MISSING = object()
_RULE_KEYS = {"from", "value", "join", "required", "default", "map", "unmapped", "lookup", "x2many", "when"}
_TOP_KEYS = {"model", "source", "key", "fields"}


class MappingError(ValueError):
    """Invalid mapping config, or a record that cannot be mapped."""


class Resolver(Protocol):
    def resolve(
        self, model: str, field: str, value: Any, domain: list[list[Any]] | None = None
    ) -> int | None: ...


@dataclass(frozen=True)
class FieldRule:
    target: str
    sources: tuple[str, ...]
    required: bool = False
    default: Any = _MISSING
    value_map: dict[Any, Any] | None = None
    lookup: tuple[str, str] | None = None  # (model, field)
    lookup_domain: tuple[tuple[Any, ...], ...] = ()
    unmapped: str = "error"  # error | warn | default
    join: bool | str = False  # True (strict) | "skip_empty"
    x2many: str | None = None  # "set"
    when: str | None = None  # path that must be non-empty for the value to count
    value: Any = _MISSING  # constant used instead of a source path

    @property
    def has_default(self) -> bool:
        return self.default is not _MISSING


@dataclass
class MappedRecord:
    zoho_id: str
    vals: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Mapping:
    model: str
    source: str
    key: str
    rules: tuple[FieldRule, ...]

    @property
    def target_fields(self) -> list[str]:
        return [r.target for r in self.rules]

    def apply(self, record: dict[str, Any], resolver: Resolver | None = None) -> MappedRecord:
        zoho_id = _clean(_get_path(record, self.key))
        if zoho_id is None:
            raise MappingError(f"{self.source} record has no {self.key!r}")
        zoho_id = str(zoho_id)

        vals: dict[str, Any] = {}
        warnings: list[str] = []
        for rule in self.rules:
            value = self._apply_rule(rule, record, zoho_id, resolver, warnings)
            if rule.x2many == "set":
                value = [[6, 0, [value] if value else []]]
            vals[rule.target] = value
        return MappedRecord(zoho_id, vals, warnings)

    def _apply_rule(
        self,
        rule: FieldRule,
        record: dict[str, Any],
        zoho_id: str,
        resolver: Resolver | None,
        warnings: list[str],
    ) -> Any:
        where = f"{self.source} {zoho_id}: {rule.target}"
        if rule.value is not _MISSING:
            return self._lookup(rule, rule.value, where, resolver, warnings)
        parts = [_clean(_get_path(record, p)) for p in rule.sources]
        if rule.when is not None and _clean(_get_path(record, rule.when)) is None:
            value = None
        elif rule.join == "skip_empty":
            value = " ".join(_fmt(v) for v in parts if v is not None) or None
        elif rule.join:
            value = None if any(v is None for v in parts) else " ".join(_fmt(v) for v in parts)
        else:
            value = next((v for v in parts if v is not None), None)

        if value is None:
            if rule.required:
                raise MappingError(f"{where} is required but {'/'.join(rule.sources)} is empty")
            if not rule.has_default:
                return False
            return self._lookup(rule, rule.default, where, resolver, warnings)

        if rule.value_map is not None:
            if value in rule.value_map:
                value = rule.value_map[value]
            elif rule.unmapped == "default":
                return self._lookup(rule, rule.default, where, resolver, warnings)
            elif rule.unmapped == "warn":
                warnings.append(f"{where}: no mapping for {value!r}; left empty")
                return False
            else:
                raise MappingError(
                    f"{where}: unexpected value {value!r}; expected one of {sorted(map(str, rule.value_map))}"
                )

        return self._lookup(rule, value, where, resolver, warnings)

    @staticmethod
    def _lookup(
        rule: FieldRule, value: Any, where: str, resolver: Resolver | None, warnings: list[str]
    ) -> Any:
        if rule.lookup is None or value is None or value is False:
            return value
        if resolver is None:
            raise MappingError(f"{where} needs a lookup resolver")
        model, lookup_field = rule.lookup
        domain = [list(d) for d in rule.lookup_domain] or None
        record_id = resolver.resolve(model, lookup_field, value, domain)
        if record_id is None:
            warnings.append(f"{where}: no {model} with {lookup_field}={value!r}; left empty")
            return False
        return record_id


def _get_path(record: dict[str, Any], path: str) -> Any:
    cur: Any = record
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _parse_rule(target: str, spec: Any) -> FieldRule:
    if not isinstance(spec, dict):
        raise MappingError(f"field {target!r}: rule must be a mapping")
    unknown = set(spec) - _RULE_KEYS
    if unknown:
        raise MappingError(f"field {target!r}: unknown keys {sorted(unknown)}")

    if "value" in spec:
        clash = set(spec) & {"from", "join", "required", "default", "map", "unmapped", "when"}
        if clash:
            raise MappingError(f"field {target!r}: 'value' is a constant; it cannot be used with {sorted(clash)}")
        src: Any = []
    else:
        src = spec.get("from")
    sources = (src,) if isinstance(src, str) else tuple(src) if isinstance(src, list) else ()
    if "value" not in spec and (not sources or not all(isinstance(s, str) and s for s in sources)):
        raise MappingError(f"field {target!r}: 'from' must be a path or a list of paths")

    value_map = spec.get("map")
    if value_map is not None and not isinstance(value_map, dict):
        raise MappingError(f"field {target!r}: 'map' must be a mapping")

    unmapped = spec.get("unmapped", "error")
    if unmapped not in ("error", "warn", "default"):
        raise MappingError(f"field {target!r}: 'unmapped' must be 'error', 'warn' or 'default'")
    if "unmapped" in spec and value_map is None:
        raise MappingError(f"field {target!r}: 'unmapped' only applies with 'map'")
    if unmapped == "default" and "default" not in spec:
        raise MappingError(f"field {target!r}: 'unmapped: default' needs a 'default'")

    lookup = spec.get("lookup")
    lookup_domain: tuple[tuple[Any, ...], ...] = ()
    if lookup is not None:
        if not (isinstance(lookup, dict) and {"model", "field"} <= set(lookup) <= {"model", "field", "domain"}):
            raise MappingError(f"field {target!r}: 'lookup' needs 'model' and 'field' (and optionally 'domain')")
        domain = lookup.get("domain", [])
        if not (isinstance(domain, list) and all(isinstance(d, list) and len(d) == 3 for d in domain)):
            raise MappingError(f"field {target!r}: lookup 'domain' must be a list of [field, operator, value]")
        lookup_domain = tuple(tuple(d) for d in domain)
        lookup = (lookup["model"], lookup["field"])

    join = spec.get("join", False)
    if join not in (True, False, "skip_empty"):
        raise MappingError(f"field {target!r}: 'join' must be true or 'skip_empty'")
    if join and len(sources) < 2:
        raise MappingError(f"field {target!r}: 'join' needs a list of at least two paths in 'from'")

    x2many = spec.get("x2many")
    if x2many not in (None, "set"):
        raise MappingError(f"field {target!r}: 'x2many' must be 'set'")

    when = spec.get("when")
    if when is not None and not (isinstance(when, str) and when):
        raise MappingError(f"field {target!r}: 'when' must be a path")

    return FieldRule(
        target=target,
        sources=sources,
        required=bool(spec.get("required", False)),
        default=spec.get("default", _MISSING),
        value_map=value_map,
        lookup=lookup,
        lookup_domain=lookup_domain,
        unmapped=unmapped,
        join=join,
        x2many=x2many,
        when=when,
        value=spec.get("value", _MISSING),
    )


def parse_mapping(data: Any, *, origin: str = "<mapping>") -> Mapping:
    if not isinstance(data, dict):
        raise MappingError(f"{origin}: top level must be a mapping")
    unknown = set(data) - _TOP_KEYS
    missing = _TOP_KEYS - set(data)
    if unknown or missing:
        raise MappingError(f"{origin}: unknown keys {sorted(unknown)}, missing keys {sorted(missing)}")
    fields = data["fields"]
    if not isinstance(fields, dict) or not fields:
        raise MappingError(f"{origin}: 'fields' must be a non-empty mapping")
    if "x_zoho_id" in fields:
        raise MappingError(f"{origin}: x_zoho_id is set from 'key', not from 'fields'")
    return Mapping(
        model=data["model"],
        source=data["source"],
        key=data["key"],
        rules=tuple(_parse_rule(t, s) for t, s in fields.items()),
    )


def load_mapping(path: str | Path) -> Mapping:
    path = Path(path)
    with path.open(encoding="utf-8") as fh:
        return parse_mapping(yaml.safe_load(fh), origin=str(path))
