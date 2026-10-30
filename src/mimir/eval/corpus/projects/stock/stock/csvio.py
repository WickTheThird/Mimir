from stock.items import Item


def parse_csv(text: str) -> list[Item]:
    items = []
    for line in text.strip().splitlines():
        sku, name, qty, level = line.split(",")
        items.append(Item(sku, name, int(qty), int(level)))
    return items


def to_csv(items: list[Item]) -> str:
    return "\n".join(f"{i.sku},{i.name},{i.qty},{i.reorder_level}" for i in items) + "\n"


def old_csv_line(item: Item) -> str:
    """Deprecated: the semicolon format used before to_csv."""
    return f"{item.sku};{item.qty}"
