from accounts.payments import PaymentQuery, list_payments

ROUTES = {
    "GET /v1/accounts/{account_id}/payments": "list_account_payments",
}


def list_account_payments(db, account_id: int, status: str | None = None, page: int = 1):
    return list_payments(db, PaymentQuery(account_id=account_id, status=status, page=page))
