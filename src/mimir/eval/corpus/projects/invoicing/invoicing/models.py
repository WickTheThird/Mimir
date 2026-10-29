from dataclasses import dataclass, field
from datetime import date


@dataclass
class LineItem:
    description: str
    quantity: int
    unit_minor: int

    @property
    def amount_minor(self) -> int:
        return self.quantity * self.unit_minor


@dataclass
class Invoice:
    number: str
    customer: str | None
    issued: date
    currency: str = "EUR"
    lines: list[LineItem] = field(default_factory=list)
