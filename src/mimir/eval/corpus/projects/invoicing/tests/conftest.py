from datetime import date

import pytest

from invoicing.models import Invoice, LineItem


@pytest.fixture
def invoice():
    return Invoice(
        number="INV-2026-001",
        customer="Acme",
        issued=date(2026, 3, 2),
        lines=[LineItem("Bricks", 3, 1250), LineItem("Labour", 2, 4000)],
    )
