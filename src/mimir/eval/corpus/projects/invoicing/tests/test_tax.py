from invoicing.tax import vat_for


def test_vat_rounds_half_up():
    assert vat_for(1000, 13.5) == 135
    assert vat_for(1001, 13.5) == 135
    assert vat_for(1003, 13.5) == 135
    assert vat_for(1004, 13.5) == 136
