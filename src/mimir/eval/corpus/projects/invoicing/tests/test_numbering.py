import pytest

from invoicing.numbering import next_number, parse_number


def test_parse_number():
    assert parse_number("INV-2026-007") == ("INV", 2026, 7)


def test_parse_rejects_garbage():
    with pytest.raises(ValueError):
        parse_number("nope")


def test_next_number_continues_the_year():
    assert next_number("INV", 2026, ["INV-2026-001", "INV-2026-002"]) == "INV-2026-003"
