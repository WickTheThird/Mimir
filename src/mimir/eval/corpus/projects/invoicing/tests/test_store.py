import pytest

from invoicing.store import InvoiceStore


def test_add_and_get(invoice):
    store = InvoiceStore()
    store.add(invoice)
    assert store.get("INV-2026-001") is invoice


def test_duplicate_rejected(invoice):
    store = InvoiceStore()
    store.add(invoice)
    with pytest.raises(ValueError):
        store.add(invoice)


def test_list_by_customer(invoice):
    store = InvoiceStore()
    store.add(invoice)
    assert store.list_by_customer("Acme") == [invoice]
