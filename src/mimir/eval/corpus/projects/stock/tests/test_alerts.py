from stock.alerts import alert_lines
from stock.items import Item
from stock.warehouse import Warehouse


def test_alert_lines():
    warehouse = Warehouse()
    warehouse.add(Item("ABC-1234", "Widget", 2, 5))
    warehouse.add(Item("XYZ-0001", "Bolt", 40, 10))
    assert alert_lines(warehouse) == ["LOW: ABC-1234 Widget (2 left)"]
