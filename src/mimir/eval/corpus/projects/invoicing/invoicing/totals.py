from invoicing.models import Invoice
from invoicing.tax import vat_for


def subtotal(invoice: Invoice) -> int:
    return sum(line.amount_minor for line in invoice.lines)


def total_with_vat(invoice: Invoice, rate_percent: float) -> int:
    net = subtotal(invoice)
    return net + vat_for(net, rate_percent)
