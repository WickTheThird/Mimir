from stock.warehouse import Warehouse


def alert_lines(warehouse: Warehouse) -> list[str]:
    return [f"LOW: {i.sku} {i.name} ({i.qty} left)" for i in warehouse.low_stock()]
