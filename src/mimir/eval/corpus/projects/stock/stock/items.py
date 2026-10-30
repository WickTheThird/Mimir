from dataclasses import dataclass

from stock.config import DEFAULT_REORDER_LEVEL


@dataclass
class Item:
    sku: str
    name: str
    qty: int
    reorder_level: int = DEFAULT_REORDER_LEVEL

    @property
    def low(self) -> bool:
        return self.qty <= self.reorder_level
