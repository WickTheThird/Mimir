from stock.csvio import old_csv_line, parse_csv, to_csv
from stock.items import Item


def test_round_trip():
    items = [Item("ABC-1234", "Widget", 3, 5), Item("XYZ-0001", "Bolt", 40, 10)]
    assert parse_csv(to_csv(items)) == items


def test_to_csv():
    assert to_csv([Item("ABC-1234", "Widget", 3, 5)]) == "ABC-1234,Widget,3,5\n"


def test_old_csv_line():
    assert old_csv_line(Item("ABC-1234", "Widget", 3, 5)) == "ABC-1234;3"
