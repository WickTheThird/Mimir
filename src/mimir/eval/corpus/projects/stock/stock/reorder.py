import math

from stock.items import Item


def reorder_quantity(item: Item, target: int) -> int:
    """Units to order to reach ``target``, in whole cases of 12."""
    need = max(0, target - item.qty)
    return math.ceil(need / 12) * 12
