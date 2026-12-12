"""Generic mapping engine semantics (independent of any real mapping file)."""

import pytest
import yaml

from zoho_odoo_sync.mapping import MappingError, load_mapping, parse_mapping


class DictResolver:
    def __init__(self, table):
        self.table = table
        self.calls = []

    def resolve(self, model, field, value, domain=None):
        self.calls.append((model, field, value, domain))
        return self.table.get((model, field, value))


def mapping(fields, **top):
    return parse_mapping({"model": "m", "source": "s", "key": "id", "fields": fields, **top})


def test_dotted_path_and_strip():
    m = mapping({"city": {"from": "addr.city"}})
    assert m.apply({"id": "1", "addr": {"city": "  Cork "}}).vals == {"city": "Cork"}


def test_first_non_empty_source():
    m = mapping({"phone": {"from": ["phone", "mobile"]}})
    assert m.apply({"id": "1", "phone": " ", "mobile": "087"}).vals["phone"] == "087"
    assert m.apply({"id": "1", "phone": "01", "mobile": "087"}).vals["phone"] == "01"


def test_empty_becomes_false_or_default():
    m = mapping({"a": {"from": "a"}, "b": {"from": "b", "default": "x"}})
    assert m.apply({"id": "1", "a": "", "b": None}).vals == {"a": False, "b": "x"}


def test_missing_nested_parent_is_empty():
    m = mapping({"city": {"from": "addr.city"}})
    assert m.apply({"id": "1", "addr": "not-a-dict"}).vals == {"city": False}


def test_required():
    m = mapping({"name": {"from": "n", "required": True}})
    with pytest.raises(MappingError, match="required"):
        m.apply({"id": "1", "n": "  "})


def test_map_known_unknown_and_default():
    strict = mapping({"t": {"from": "t", "map": {"a": 1}}})
    assert strict.apply({"id": "1", "t": "a"}).vals["t"] == 1
    with pytest.raises(MappingError, match="unexpected value 'zzz'"):
        strict.apply({"id": "1", "t": "zzz"})
    lenient = mapping({"t": {"from": "t", "map": {"a": 1}, "default": 0, "unmapped": "default"}})
    assert lenient.apply({"id": "1", "t": "zzz"}).vals["t"] == 0


def test_default_covers_empty_only_unless_unmapped_default():
    m = mapping({"t": {"from": "t", "map": {"a": 1}, "default": 0}})
    assert m.apply({"id": "1", "t": ""}).vals["t"] == 0
    with pytest.raises(MappingError, match="unexpected value 'zzz'"):
        m.apply({"id": "1", "t": "zzz"})


def test_default_goes_through_lookup():
    m = mapping({"u": {"from": "u", "map": {"pcs": "Units", "kg": "kg"}, "default": "Units",
                       "lookup": {"model": "uom.uom", "field": "name"}}})
    r = DictResolver({("uom.uom", "name", "Units"): 1, ("uom.uom", "name", "kg"): 12})
    assert m.apply({"id": "1", "u": ""}, r).vals["u"] == 1
    assert m.apply({"id": "1", "u": "kg"}, r).vals["u"] == 12
    with pytest.raises(MappingError, match="unexpected value 'box'"):
        m.apply({"id": "1", "u": "box"}, r)


def test_unmapped_warn():
    m = mapping({"t": {"from": "t", "map": {30: "30 Days"}, "unmapped": "warn"}})
    assert m.apply({"id": "1", "t": 30}).vals["t"] == "30 Days"
    out = m.apply({"id": "1", "t": 60})
    assert out.vals["t"] is False
    assert "no mapping for 60" in out.warnings[0]


def test_map_then_lookup():
    m = mapping({"t": {"from": "t", "map": {0: "Immediate"}, "lookup": {"model": "x", "field": "name"}}})
    r = DictResolver({("x", "name", "Immediate"): 9})
    assert m.apply({"id": "1", "t": 0}, r).vals["t"] == 9  # 0 is a value, not empty


def test_map_false_value_is_kept():
    m = mapping({"active": {"from": "s", "map": {"inactive": False}, "default": True}})
    assert m.apply({"id": "1", "s": "inactive"}).vals["active"] is False


def test_lookup_hit_miss_and_no_resolver():
    m = mapping({"country_id": {"from": "c", "lookup": {"model": "res.country", "field": "name"}}})
    r = DictResolver({("res.country", "name", "Ireland"): 101})
    assert m.apply({"id": "1", "c": "Ireland"}, r).vals["country_id"] == 101
    out = m.apply({"id": "1", "c": "Atlantis"}, r)
    assert out.vals["country_id"] is False
    assert "Atlantis" in out.warnings[0]
    # Empty source never calls the resolver.
    r.calls.clear()
    assert m.apply({"id": "1", "c": ""}, r).vals["country_id"] is False
    assert r.calls == []
    with pytest.raises(MappingError, match="resolver"):
        m.apply({"id": "1", "c": "Ireland"})


def test_join_formats_numbers_and_needs_all_parts():
    m = mapping({"t": {"from": ["rate", "kind"], "join": True}})
    assert m.apply({"id": "1", "rate": 23.0, "kind": "goods"}).vals["t"] == "23 goods"
    assert m.apply({"id": "1", "rate": 13.5, "kind": "service"}).vals["t"] == "13.5 service"
    assert m.apply({"id": "1", "rate": 0, "kind": "goods"}).vals["t"] == "0 goods"
    assert m.apply({"id": "1", "rate": "", "kind": "goods"}).vals["t"] is False
    assert m.apply({"id": "1", "rate": 23}).vals["t"] is False


def test_lookup_domain_passed_to_resolver():
    m = mapping({"t": {"from": "t", "lookup": {"model": "account.tax", "field": "name",
                                                "domain": [["type_tax_use", "=", "sale"]]}}})
    r = DictResolver({("account.tax", "name", "23% G"): 1})
    assert m.apply({"id": "1", "t": "23% G"}, r).vals["t"] == 1
    assert r.calls == [("account.tax", "name", "23% G", [["type_tax_use", "=", "sale"]])]


def test_x2many_set():
    m = mapping({"t": {"from": "t", "lookup": {"model": "x", "field": "name"}, "x2many": "set"}})
    r = DictResolver({("x", "name", "A"): 7})
    assert m.apply({"id": "1", "t": "A"}, r).vals["t"] == [[6, 0, [7]]]
    assert m.apply({"id": "1", "t": ""}, r).vals["t"] == [[6, 0, []]]  # empty clears
    out = m.apply({"id": "1", "t": "missing"}, r)
    assert out.vals["t"] == [[6, 0, []]] and out.warnings


def test_key_becomes_string_zoho_id():
    m = mapping({"a": {"from": "a"}})
    assert m.apply({"id": 460000000099999, "a": "x"}).zoho_id == "460000000099999"
    with pytest.raises(MappingError, match="no 'id'"):
        m.apply({"a": "x"})


@pytest.mark.parametrize(
    "bad, match",
    [
        ({"model": "m", "source": "s", "key": "id"}, "missing keys"),
        ({"model": "m", "source": "s", "key": "id", "fields": {}, "extra": 1}, "unknown keys"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"a": {"from": "a", "typo": 1}}}, "unknown keys"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"a": {}}}, "'from'"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"a": {"from": "a", "map": [1]}}}, "'map'"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"a": {"from": "a", "lookup": {"model": "x"}}}}, "'lookup'"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"x_zoho_id": {"from": "id"}}}, "x_zoho_id"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"a": {"from": "a", "unmapped": "warn"}}}, "only applies"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"a": {"from": "a", "map": {}, "unmapped": "x"}}}, "'unmapped'"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"a": {"from": "a", "map": {}, "unmapped": "default"}}}, "needs a 'default'"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"a": {"from": "a", "join": True}}}, "'join'"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"a": {"from": "a", "x2many": "add"}}}, "'x2many'"),
        ({"model": "m", "source": "s", "key": "id", "fields": {"a": {"from": "a", "lookup": {"model": "x", "field": "n", "domain": ["bad"]}}}}, "'domain'"),
    ],
)
def test_invalid_config(bad, match):
    with pytest.raises(MappingError, match=match):
        parse_mapping(bad)


def test_load_from_yaml_file(tmp_path):
    path = tmp_path / "m.yaml"
    path.write_text(yaml.safe_dump({"model": "m", "source": "s", "key": "id", "fields": {"a": {"from": "a"}}}))
    assert load_mapping(path).target_fields == ["a"]


def test_when_path_empty_makes_value_empty():
    m = mapping({"t": {"from": "pct", "when": "tax_id", "map": {0: "zero"}}})
    assert m.apply({"id": 1, "pct": 0, "tax_id": ""}).vals["t"] is False
    assert m.apply({"id": 1, "pct": 0}).vals["t"] is False
    assert m.apply({"id": 1, "pct": 0, "tax_id": "7"}).vals["t"] == "zero"


def test_when_empty_still_honours_required_and_default():
    with pytest.raises(MappingError, match="required"):
        mapping({"t": {"from": "v", "when": "w", "required": True}}).apply({"id": 1, "v": "x"})
    assert mapping({"t": {"from": "v", "when": "w", "default": "d"}}).apply({"id": 1, "v": "x"}).vals["t"] == "d"


def test_when_must_be_a_path():
    with pytest.raises(MappingError, match="'when' must be a path"):
        mapping({"t": {"from": "v", "when": ""}})


def test_constant_value_with_lookup():
    m = mapping({"location_id": {"value": "WH/Stock", "lookup": {"model": "stock.location", "field": "complete_name"}}})
    r = DictResolver({("stock.location", "complete_name", "WH/Stock"): 5})
    assert m.apply({"id": "1", "location_id": "ignored"}, r).vals == {"location_id": 5}


def test_constant_value_without_lookup_and_unresolved():
    assert mapping({"x": {"value": 0}}).apply({"id": "1"}).vals == {"x": 0}
    m = mapping({"loc": {"value": "Nowhere", "lookup": {"model": "stock.location", "field": "complete_name"}}})
    out = m.apply({"id": "1"}, DictResolver({}))
    assert out.vals == {"loc": False} and "no stock.location with complete_name='Nowhere'" in out.warnings[0]


@pytest.mark.parametrize("extra", [{"from": "a"}, {"default": 1}, {"map": {}}, {"required": True}, {"when": "a"}])
def test_constant_value_rejects_source_rules(extra):
    with pytest.raises(MappingError, match="'value' is a constant"):
        mapping({"x": {"value": 1, **extra}})
