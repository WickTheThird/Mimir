from datetime import date, timedelta

from invoicing.config import PAYMENT_TERMS_DAYS


def due_date(issued: date, terms_days: int = PAYMENT_TERMS_DAYS) -> date:
    return issued + timedelta(days=terms_days)
