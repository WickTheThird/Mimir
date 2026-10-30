from stock.items import Item
from stock.sku import normalize_sku


class Warehouse:
    def __init__(self) -> None:
        self.items: dict[str, Item] = {}

    def add(self, item: Item) -> None:
        item.sku = normalize_sku(item.sku)
        self.items[item.sku] = item

    def receive(self, sku: str, qty: int) -> None:
        self.items[normalize_sku(sku)].qty += qty

    def ship(self, sku: str, qty: int) -> None:
        item = self.items[normalize_sku(sku)]
        if qty > item.qty:
            raise ValueError(f"only {item.qty} of {item.sku} in stock")
        item.qty -= qty

    def low_stock(self) -> list[Item]:
        return [i for i in self.items.values() if i.qty <= i.reorder_level]
