from accounts.payments import PaymentQuery, list_payments
from accounts.routes import ROUTES


class FakeDb:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def fetch_all(self, sql, params):
        self.calls.append((sql, params))
        return self.rows


def test_list_payments_filters_by_account_and_pages():
    db = FakeDb([{"id": 1}])
    assert list_payments(db, PaymentQuery(account_id=7, page=2)) == [{"id": 1}]
    sql, params = db.calls[0]
    assert "account_id = %s" in sql and params == [7, 50, 50]


def test_routes():
    assert "GET /v1/accounts/{account_id}/payments" in ROUTES
