from invoicing.models import Invoice


class InvoiceStore:
    def __init__(self) -> None:
        self._by_number: dict[str, Invoice] = {}

    def add(self, invoice: Invoice) -> None:
        if invoice.number in self._by_number:
            raise ValueError(f"duplicate invoice number {invoice.number}")
        self._by_number[invoice.number] = invoice

    def get(self, number: str) -> Invoice:
        return self._by_number[number]

    def list_by_customer(self, customer: str) -> list[Invoice]:
        return [i for i in self._by_number.values() if i.customer == customer]

    def numbers(self) -> list[str]:
        return sorted(self._by_number)
