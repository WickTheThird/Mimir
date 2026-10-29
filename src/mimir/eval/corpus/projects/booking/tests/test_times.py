from booking.times import format_time, overlaps, parse_time


def test_parse_time():
    assert parse_time("09:30") == 570


def test_format_time():
    assert format_time(570) == "09:30"


def test_overlaps():
    assert overlaps(540, 600, 570, 630)
    assert not overlaps(540, 600, 600, 660)
