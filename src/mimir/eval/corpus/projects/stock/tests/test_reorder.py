from stock.items import Item
from stock.reorder import reorder_quantity


def test_reorder_rounds_up_to_cases():
    assert reorder_quantity(Item("ABC-1234", "Widget", 2, 5), 20) == 24


def test_nothing_needed():
    assert reorder_quantity(Item("ABC-1234", "Widget", 30, 5), 20) == 0
