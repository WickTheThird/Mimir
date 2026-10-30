import pytest

from stock.items import Item
from stock.warehouse import Warehouse


def make():
    warehouse = Warehouse()
    warehouse.add(Item("abc-1234", "Widget", 10, 3))
    return warehouse


def test_receive_and_ship():
    warehouse = make()
    warehouse.receive("ABC-1234", 5)
    warehouse.ship("abc-1234", 12)
    assert warehouse.items["ABC-1234"].qty == 3


def test_ship_too_many():
    with pytest.raises(ValueError):
        make().ship("ABC-1234", 11)


def test_low_stock():
    warehouse = make()
    warehouse.ship("ABC-1234", 7)
    assert [i.sku for i in warehouse.low_stock()] == ["ABC-1234"]
