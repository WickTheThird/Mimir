import pytest

from stock.sku import normalize_sku


def test_normalize():
    assert normalize_sku("abc-1234") == "ABC-1234"


def test_reject():
    with pytest.raises(ValueError):
        normalize_sku("AB-12")
