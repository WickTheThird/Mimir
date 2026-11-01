from dataclasses import dataclass

PAGE_SIZE = 50


@dataclass
class PaymentQuery:
    account_id: int
    status: str | None = None
    page: int = 1


def list_payments(db, query: PaymentQuery) -> list[dict]:
    sql = "SELECT * FROM payments WHERE account_id = %s"
    params: list = [query.account_id]
    if query.status:
        sql += " AND status = %s"
        params.append(query.status)
    sql += " ORDER BY created_at DESC LIMIT %s OFFSET %s"
    params += [PAGE_SIZE, (query.page - 1) * PAGE_SIZE]
    return db.fetch_all(sql, params)
