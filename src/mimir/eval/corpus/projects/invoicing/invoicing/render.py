from invoicing.due import due_date
from invoicing.models import Invoice
from invoicing.money import format_minor
from invoicing.totals import subtotal, total_with_vat


def render_text(invoice: Invoice, rate_percent: float = 23.0) -> str:
    lines = [f"Invoice {invoice.number}", f"Customer: {invoice.customer}"]
    for line in invoice.lines:
        amount = format_minor(line.amount_minor, invoice.currency)
        lines.append(f"  {line.description} x{line.quantity}  {amount}")
    lines.append(f"Subtotal: {format_minor(subtotal(invoice), invoice.currency)}")
    total = total_with_vat(invoice, rate_percent)
    lines.append(f"Total: {format_minor(total, invoice.currency)}")
    lines.append(f"Due: {due_date(invoice.issued).isoformat()}")
    return "\n".join(lines)


def legacy_render(invoice: Invoice) -> str:
    """Deprecated: the one-line format used before render_text."""
    return f"{invoice.number};{invoice.customer};{subtotal(invoice)}"
