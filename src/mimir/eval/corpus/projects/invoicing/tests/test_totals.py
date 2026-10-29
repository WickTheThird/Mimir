from invoicing.totals import subtotal, total_with_vat


def test_subtotal(invoice):
    assert subtotal(invoice) == 3 * 1250 + 2 * 4000


def test_total_with_vat(invoice):
    assert total_with_vat(invoice, 23.0) == 11750 + 2703
